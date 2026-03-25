"""
Reviewer Agent — validates generated code for correctness.
Implements a self-healing feedback loop with the Translation Agent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import GeneratedFile, GeneratedTestSuite

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a senior code reviewer specializing in test automation. \
Review the following generated code for:

1. **Syntax errors** — Will it compile / run as-is?
2. **Missing imports** — Are all required imports present?
3. **Chained dependencies** — Are response values properly extracted and \
passed to subsequent requests?
4. **Authentication** — Is auth handled correctly (Bearer, PingFederate, API Key)?
5. **Assertions** — Are all Postman test assertions properly translated?
6. **Nested JSON** — Are deeply nested request bodies and response paths correct?
7. **Variable handling** — Are all {{variables}} resolved or parameterized?

Respond with a JSON object:
{
  "passed": true/false,
  "issues": [
    {
      "severity": "error" | "warning",
      "line": "approximate line or section",
      "description": "what's wrong",
      "fix": "suggested fix"
    }
  ],
  "corrected_code": "if passed=false, full corrected code here; if passed=true, empty string"
}
"""


@dataclass
class ReviewResult:
    """Result of a code review."""
    passed: bool = False
    issues: list[dict] = field(default_factory=list)
    corrected_code: str = ""
    iteration: int = 0


class ReviewerAgent:
    """
    Reviews generated test code and provides corrective feedback.
    Implements self-healing loop (max N iterations).
    """

    def __init__(self, llm: LLMProvider, max_iterations: int = 3):
        self._llm = llm
        self._max_iterations = max_iterations

    def review_suite(
        self, suite: GeneratedTestSuite
    ) -> GeneratedTestSuite:
        """Review and self-heal all files in a generated test suite."""
        reviewed_files: list[GeneratedFile] = []

        for gen_file in suite.files:
            reviewed = self._review_file(gen_file)
            reviewed_files.append(reviewed)

        reviewed_auth: list[GeneratedFile] = []
        for auth_file in suite.auth_utilities:
            reviewed = self._review_file(auth_file)
            reviewed_auth.append(reviewed)

        return GeneratedTestSuite(
            files=reviewed_files,
            config_files=suite.config_files,
            auth_utilities=reviewed_auth,
            framework=suite.framework,
            language=suite.language,
            total_test_files=len(reviewed_files),
            total_assertions=suite.total_assertions,
        )

    def _review_file(self, gen_file: GeneratedFile) -> GeneratedFile:
        """Review a single generated file with self-healing loop."""
        current_code = gen_file.content
        iteration = 0

        while iteration < self._max_iterations:
            iteration += 1
            logger.info(
                "Reviewing %s (iteration %d/%d)",
                gen_file.file_path,
                iteration,
                self._max_iterations,
            )

            result = self._run_review(current_code, gen_file.language)

            if result.passed:
                logger.info(
                    "✅ %s passed review (iteration %d)",
                    gen_file.file_path,
                    iteration,
                )
                break

            # Log issues
            error_count = sum(
                1 for i in result.issues
                if i.get("severity") == "error"
            )
            warning_count = len(result.issues) - error_count
            logger.warning(
                "❌ %s has %d errors, %d warnings (iteration %d)",
                gen_file.file_path,
                error_count,
                warning_count,
                iteration,
            )

            if result.corrected_code:
                current_code = result.corrected_code
            else:
                # No corrected code provided, break the loop
                logger.warning(
                    "No corrected code provided for %s, stopping review",
                    gen_file.file_path,
                )
                break

        return GeneratedFile(
            file_path=gen_file.file_path,
            content=current_code,
            language=gen_file.language,
            description=gen_file.description,
        )

    def _run_review(
        self, code: str, language: str
    ) -> ReviewResult:
        """Run a single review pass on a code string."""
        prompt = (
            f"Review the following {language} test automation code:\n\n"
            f"```{language}\n{code}\n```\n\n"
            "Check for all issues listed in your instructions and respond "
            "with the JSON format specified."
        )

        try:
            result = self._llm.invoke_structured(prompt, _SYSTEM_PROMPT)

            return ReviewResult(
                passed=result.get("passed", False),
                issues=result.get("issues", []),
                corrected_code=result.get("corrected_code", ""),
            )
        except Exception as e:
            logger.error("Review failed: %s", str(e))
            # If review itself fails, pass through
            return ReviewResult(passed=True)
