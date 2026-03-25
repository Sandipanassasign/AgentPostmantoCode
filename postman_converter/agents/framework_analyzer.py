"""
Framework Analyzer Agent — scans an existing automation codebase
and produces a FrameworkBlueprint describing its patterns.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import FrameworkBlueprint

logger = logging.getLogger(__name__)

# ── File extension → language mapping ─────────────────────────────────

_LANG_MAP = {
    ".java": "java",
    ".ts": "typescript",
    ".js": "javascript",
    ".py": "python",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".go": "go",
}

# ── Framework detection markers ───────────────────────────────────────

_FRAMEWORK_MARKERS = {
    "restassured": [
        "io.restassured",
        "RestAssured",
        "given()",
        ".when()",
        ".then()",
    ],
    "playwright": [
        "@playwright",
        "playwright",
        "page.goto",
        "request.newContext",
        "APIRequestContext",
    ],
    "axios": ["axios", "axios.get", "axios.post"],
    "requests": ["import requests", "requests.get", "requests.post"],
    "karate": ["karate", "Feature:", "Scenario:"],
    "cypress": ["cy.", "cypress", "describe("],
    "testng": ["@Test", "org.testng", "TestNG"],
    "junit": ["@Test", "org.junit", "JUnit"],
    "pytest": ["def test_", "pytest", "@pytest"],
    "jest": ["describe(", "it(", "expect(", "jest"],
}

_SYSTEM_PROMPT = """\
You are a senior test automation architect. Analyze the following code samples \
from an existing test automation framework and produce a structured analysis. \
Focus on identifying:
1. The primary testing framework (RestAssured, Playwright, Axios, etc.)
2. The programming language
3. Base test class patterns (inheritance, setup/teardown)
4. HTTP client patterns (wrapper classes, helper methods)
5. Assertion style (assertThat, assertEquals, expect, etc.)
6. Configuration loading (properties files, YAML, env vars)
7. Package/directory naming conventions
8. Test naming conventions (camelCase, snake_case, etc.)

Return your analysis as a JSON object with these keys:
{
  "framework_name": "...",
  "language": "...",
  "base_test_class": "...",
  "base_test_import": "...",
  "http_client_class": "...",
  "assertion_style": "...",
  "config_mechanism": "...",
  "package_pattern": "...",
  "test_annotation": "...",
  "naming_convention": "...",
  "sample_patterns": ["pattern1", "pattern2"]
}
"""


class FrameworkAnalyzerAgent:
    """
    Scans an existing test automation project directory
    and produces a FrameworkBlueprint.
    """

    def __init__(self, llm: LLMProvider):
        self._llm = llm
        self._cache: dict[str, FrameworkBlueprint] = {}

    def analyze(
        self,
        project_path: str,
        force_refresh: bool = False,
    ) -> FrameworkBlueprint:
        """
        Analyze a project directory and return a FrameworkBlueprint.
        Results are cached by project path.
        """
        cache_key = os.path.abspath(project_path)

        if not force_refresh and cache_key in self._cache:
            logger.info("Returning cached blueprint for: %s", cache_key)
            return self._cache[cache_key]

        logger.info("Analyzing framework at: %s", project_path)

        # Step 1: Scan files and detect language/framework
        scan_result = self._scan_project(project_path)

        # Step 2: Collect representative code samples
        samples = self._collect_samples(project_path, scan_result)

        # Step 3: Use LLM to produce a detailed blueprint
        blueprint = self._analyze_with_llm(samples, scan_result)

        # Cache the result
        self._cache[cache_key] = blueprint
        logger.info(
            "Blueprint generated: framework=%s, language=%s",
            blueprint.framework_name,
            blueprint.language,
        )
        return blueprint

    # ── Internal Methods ───────────────────────────────────────────────

    def _scan_project(self, project_path: str) -> dict:
        """Scan the project to identify language and framework."""
        result = {
            "languages": {},
            "frameworks": {},
            "directory_structure": {},
            "config_files": [],
        }

        root = Path(project_path)
        if not root.exists():
            raise FileNotFoundError(
                f"Project path does not exist: {project_path}"
            )

        for file_path in root.rglob("*"):
            if file_path.is_dir():
                continue
            # Skip hidden / build directories
            parts = file_path.parts
            if any(
                p.startswith(".") or p in ("node_modules", "target", "build", "dist", "__pycache__", "venv")
                for p in parts
            ):
                continue

            ext = file_path.suffix.lower()
            if ext in _LANG_MAP:
                lang = _LANG_MAP[ext]
                result["languages"][lang] = (
                    result["languages"].get(lang, 0) + 1
                )

            # Detect config files
            if file_path.name in (
                "pom.xml", "build.gradle", "package.json",
                "tsconfig.json", "pytest.ini", "setup.py",
                "requirements.txt", "playwright.config.ts",
                "playwright.config.js",
            ):
                result["config_files"].append(str(file_path))

        # Record directory structure
        for child in root.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                result["directory_structure"][child.name] = "directory"

        return result

    def _collect_samples(
        self, project_path: str, scan_result: dict
    ) -> list[dict[str, str]]:
        """Collect representative code samples (max 5 files, 150 lines each)."""
        samples: list[dict[str, str]] = []
        root = Path(project_path)
        max_samples = 5
        max_lines = 150

        # Prioritize test files
        test_patterns = ["**/test*", "**/Test*", "**/*Test*", "**/*test*", "**/*spec*", "**/*Spec*"]

        collected_paths: set[str] = set()

        for pattern in test_patterns:
            if len(samples) >= max_samples:
                break
            for fp in root.rglob(pattern):
                if len(samples) >= max_samples:
                    break
                if not fp.is_file():
                    continue
                if fp.suffix.lower() not in _LANG_MAP:
                    continue
                if str(fp) in collected_paths:
                    continue
                # Skip build artifacts
                parts_str = str(fp)
                if any(skip in parts_str for skip in ("node_modules", "target", "build", "__pycache__")):
                    continue

                try:
                    content = fp.read_text(encoding="utf-8", errors="ignore")
                    lines = content.splitlines()[:max_lines]
                    samples.append({
                        "path": str(fp.relative_to(root)),
                        "content": "\n".join(lines),
                    })
                    collected_paths.add(str(fp))
                except Exception:
                    continue

        # If we don't have enough test files, pick other source files
        if len(samples) < max_samples:
            for ext in _LANG_MAP:
                if len(samples) >= max_samples:
                    break
                for fp in root.rglob(f"*{ext}"):
                    if len(samples) >= max_samples:
                        break
                    if str(fp) in collected_paths:
                        continue
                    parts_str = str(fp)
                    if any(skip in parts_str for skip in ("node_modules", "target", "build", "__pycache__")):
                        continue
                    try:
                        content = fp.read_text(encoding="utf-8", errors="ignore")
                        lines = content.splitlines()[:max_lines]
                        samples.append({
                            "path": str(fp.relative_to(root)),
                            "content": "\n".join(lines),
                        })
                        collected_paths.add(str(fp))
                    except Exception:
                        continue

        return samples

    def _analyze_with_llm(
        self, samples: list[dict[str, str]], scan_result: dict
    ) -> FrameworkBlueprint:
        """Use the LLM to analyze code samples and produce a Blueprint."""
        # Build the prompt
        prompt_parts = [
            "Analyze the following existing test automation codebase.\n",
            f"Detected languages: {scan_result['languages']}\n",
            f"Config files found: {scan_result['config_files']}\n",
            f"Directory structure: {list(scan_result['directory_structure'].keys())}\n\n",
        ]

        for i, sample in enumerate(samples, 1):
            prompt_parts.append(
                f"--- File {i}: {sample['path']} ---\n"
                f"```\n{sample['content']}\n```\n\n"
            )

        prompt = "".join(prompt_parts)

        try:
            result = self._llm.invoke_structured(prompt, _SYSTEM_PROMPT)

            return FrameworkBlueprint(
                framework_name=result.get("framework_name", "unknown"),
                language=result.get("language", "unknown"),
                base_test_class=result.get("base_test_class"),
                base_test_import=result.get("base_test_import"),
                http_client_class=result.get("http_client_class"),
                assertion_style=result.get("assertion_style", ""),
                config_mechanism=result.get("config_mechanism", ""),
                package_pattern=result.get("package_pattern", ""),
                test_annotation=result.get("test_annotation", ""),
                naming_convention=result.get("naming_convention", "camelCase"),
                sample_patterns=result.get("sample_patterns", []),
                directory_structure=scan_result.get(
                    "directory_structure", {}
                ),
            )
        except Exception as e:
            logger.error("LLM analysis failed: %s", str(e))
            # Fallback: static analysis only
            return self._static_fallback(samples, scan_result)

    def _static_fallback(
        self, samples: list[dict[str, str]], scan_result: dict
    ) -> FrameworkBlueprint:
        """Fallback blueprint using static analysis when LLM is unavailable."""
        # Detect framework from code content
        all_content = " ".join(s["content"] for s in samples)
        detected_framework = "unknown"
        for fw, markers in _FRAMEWORK_MARKERS.items():
            if any(m in all_content for m in markers):
                detected_framework = fw
                break

        # Detect primary language
        lang_counts = scan_result.get("languages", {})
        primary_lang = (
            max(lang_counts, key=lang_counts.get) if lang_counts else "unknown"
        )

        return FrameworkBlueprint(
            framework_name=detected_framework,
            language=primary_lang,
            directory_structure=scan_result.get("directory_structure", {}),
        )
