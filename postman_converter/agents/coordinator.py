"""
Coordinator Agent — the main orchestrator that ties all agents together.
Implements the full pipeline: Sanitize → Parse → Analyze → Translate → Review → Package.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from postman_converter.config import AgentConfig
from postman_converter.llm_provider import LLMProvider
from postman_converter.models import (
    FrameworkBlueprint,
    GeneratedTestSuite,
    NormalizedCollection,
)
from postman_converter.agents.sanitizer import SanitizerAgent
from postman_converter.agents.parser import ParserAgent
from postman_converter.agents.framework_analyzer import FrameworkAnalyzerAgent
from postman_converter.agents.translator import TranslationAgent
from postman_converter.agents.reviewer import ReviewerAgent
from postman_converter.agents.packager import PackagerAgent

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Result of a full pipeline execution."""
    success: bool = False
    collection_name: str = ""
    total_requests: int = 0
    total_files_generated: int = 0
    output_path: str = ""
    sanitizer_findings: int = 0
    review_iterations: int = 0
    execution_time_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)

    # Intermediate results for inspection
    normalized_collection: Optional[NormalizedCollection] = None
    blueprint: Optional[FrameworkBlueprint] = None
    suite: Optional[GeneratedTestSuite] = None


class CoordinatorAgent:
    """
    The man-in-the-middle orchestrator.
    Routes user input through the full agent pipeline.
    """

    def __init__(self, config: Optional[AgentConfig] = None):
        self.config = config or AgentConfig.from_env()

        # Validate config
        errors = self.config.validate()
        if errors:
            logger.warning("Config validation warnings: %s", errors)

        # Initialize LLM provider
        self._llm = LLMProvider(self.config)

        # Initialize agents
        self._sanitizer = SanitizerAgent()
        self._parser = ParserAgent()
        self._analyzer = FrameworkAnalyzerAgent(self._llm)
        self._translator = TranslationAgent(self._llm)
        self._reviewer = ReviewerAgent(
            self._llm,
            max_iterations=self.config.max_review_iterations,
        )
        self._packager = PackagerAgent()

    # ── Main Pipeline ──────────────────────────────────────────────────

    def run(
        self,
        postman_json: dict[str, Any] | str,
        target_framework: str = "restassured",
        target_language: str = "java",
        existing_project_path: Optional[str] = None,
        output_dir: str = "./output",
        skip_review: bool = False,
    ) -> PipelineResult:
        """
        Execute the full conversion pipeline.

        Args:
            postman_json: Postman collection dict or file path
            target_framework: Target framework (restassured, playwright, etc.)
            target_language: Target language (java, typescript, etc.)
            existing_project_path: Path to existing framework (for Blueprint)
            output_dir: Output directory for generated files
            skip_review: Skip the review step (faster, less safe)

        Returns:
            PipelineResult with all details
        """
        start_time = time.time()
        result = PipelineResult()
        self._packager = PackagerAgent(output_dir=output_dir)

        try:
            # Step 1: Load collection
            logger.info("═" * 60)
            logger.info("Step 1/6: Loading Postman collection…")
            collection_data = self._load_collection(postman_json)

            # Step 2: Sanitize
            logger.info("═" * 60)
            logger.info("Step 2/6: Sanitizing sensitive data…")
            sanitized = self._sanitizer.sanitize_collection(collection_data)
            result.sanitizer_findings = len(self._sanitizer.findings)
            logger.info(
                "Sanitized: %d findings redacted",
                result.sanitizer_findings,
            )

            # Step 3: Parse
            logger.info("═" * 60)
            logger.info("Step 3/6: Parsing collection…")
            normalized = self._parser.parse(sanitized)
            result.normalized_collection = normalized
            result.collection_name = normalized.name
            result.total_requests = normalized.total_requests
            logger.info(
                "Parsed: %d requests, %d folders, %d chained dependencies",
                normalized.total_requests,
                normalized.total_folders,
                len(normalized.execution_order),
            )

            # Step 4: Analyze existing framework (if provided)
            blueprint = None
            if existing_project_path:
                logger.info("═" * 60)
                logger.info("Step 4/6: Analyzing existing framework…")
                blueprint = self._analyzer.analyze(existing_project_path)
                result.blueprint = blueprint
                logger.info(
                    "Blueprint: %s (%s)",
                    blueprint.framework_name,
                    blueprint.language,
                )

                # Override target from blueprint if detected
                if blueprint.framework_name != "unknown":
                    target_framework = blueprint.framework_name
                if blueprint.language != "unknown":
                    target_language = blueprint.language
            else:
                logger.info("Step 4/6: No existing framework — skipping…")

            # Step 5: Translate
            logger.info("═" * 60)
            logger.info(
                "Step 5/6: Generating %s (%s) code…",
                target_framework,
                target_language,
            )
            suite = self._translator.translate(
                collection=normalized,
                target_framework=target_framework,
                target_language=target_language,
                blueprint=blueprint,
            )

            # Step 6: Review (self-healing loop)
            if not skip_review:
                logger.info("═" * 60)
                logger.info("Step 6/6: Reviewing generated code…")
                suite = self._reviewer.review_suite(suite)
            else:
                logger.info("Step 6/6: Review skipped.")

            result.suite = suite

            # Package output
            logger.info("═" * 60)
            logger.info("Packaging output…")

            if existing_project_path:
                written = self._packager.package_inject(
                    suite, existing_project_path
                )
                result.output_path = existing_project_path
                result.total_files_generated = len(written)
            else:
                zip_path = self._packager.package_standalone(suite)
                result.output_path = zip_path
                result.total_files_generated = (
                    len(suite.files)
                    + len(suite.config_files)
                    + len(suite.auth_utilities)
                )

            result.success = True

        except Exception as e:
            logger.error("Pipeline failed: %s", str(e), exc_info=True)
            result.errors.append(str(e))

        result.execution_time_seconds = round(
            time.time() - start_time, 2
        )

        self._log_summary(result)
        return result

    # ── Helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _load_collection(
        source: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """Load collection from dict or file path."""
        if isinstance(source, dict):
            return source
        if isinstance(source, str):
            path = Path(source)
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            else:
                # Try parsing as JSON string
                try:
                    return json.loads(source)
                except json.JSONDecodeError:
                    raise FileNotFoundError(
                        f"Cannot load collection: {source}"
                    )
        raise ValueError(
            "postman_json must be a dict, file path, or JSON string"
        )

    @staticmethod
    def _log_summary(result: PipelineResult) -> None:
        """Log a final summary of the pipeline execution."""
        logger.info("═" * 60)
        logger.info("PIPELINE SUMMARY")
        logger.info("═" * 60)
        logger.info("Status:          %s", "✅ SUCCESS" if result.success else "❌ FAILED")
        logger.info("Collection:      %s", result.collection_name)
        logger.info("Total requests:  %d", result.total_requests)
        logger.info("Files generated: %d", result.total_files_generated)
        logger.info("Secrets redacted:%d", result.sanitizer_findings)
        logger.info("Output:          %s", result.output_path)
        logger.info("Time:            %.2fs", result.execution_time_seconds)
        if result.errors:
            for err in result.errors:
                logger.error("Error: %s", err)
        logger.info("═" * 60)
