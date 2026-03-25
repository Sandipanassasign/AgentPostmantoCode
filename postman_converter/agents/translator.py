"""
Translation Agent — the core code generator.
Uses the Framework Blueprint + Normalized API Model to produce
automation test code matching the user's existing framework patterns.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import (
    ApiRequest,
    AuthConfig,
    AuthType,
    FrameworkBlueprint,
    GeneratedFile,
    GeneratedTestSuite,
    NormalizedCollection,
)

logger = logging.getLogger(__name__)


# ── System Prompts ─────────────────────────────────────────────────────

_BASE_SYSTEM_PROMPT = """\
You are an expert test automation engineer. Your job is to convert \
API request metadata into production-ready, executable test code.

Rules:
1. Generate COMPLETE, RUNNABLE code — no placeholders or TODOs.
2. Follow the framework patterns and conventions provided in the Blueprint.
3. Properly handle chained request dependencies (extract response values, pass to next request).
4. Generate proper assertions from the Postman test scripts.
5. Use environment variables / config for base URLs and secrets, never hardcode.
6. Generate proper auth handling (Bearer tokens, PingFederate OAuth2).
7. Preserve nested JSON structures exactly in request bodies.
8. Add meaningful comments for complex logic.
"""

_RESTASSURED_SYSTEM = """\
You are generating Java RestAssured test code.

Conventions:
- Use RestAssured's given/when/then fluent API
- Use @Test annotations (TestNG or JUnit 5 based on blueprint)
- Extract response values using .extract().path() or .extract().jsonPath()
- Use Hamcrest matchers for assertions (equalTo, hasSize, etc.)
- Use a properties/YAML config for base URLs
- For chained requests: extract values from responses and store in class-level variables
- For PingFederate: create a separate auth utility class
"""

_PLAYWRIGHT_SYSTEM = """\
You are generating TypeScript Playwright API test code.

Conventions:
- Use Playwright's APIRequestContext for API testing
- Use test() blocks with descriptive names
- Use expect() for assertions
- Extract response values using response.json() and destructuring
- Use .env or playwright.config.ts for base URLs
- For chained requests: use test.step() or sequential test flow
- For PingFederate: create a separate auth helper module
"""

_AXIOS_SYSTEM = """\
You are generating JavaScript/TypeScript test code using Axios HTTP client with Jest.

Conventions:
- Use axios for HTTP requests (axios.get, axios.post, etc.)
- Use Jest describe/it/test blocks with descriptive names
- Use expect() for Jest assertions (toBe, toEqual, toHaveProperty, etc.)
- Extract response values using response.data and dot notation or destructuring
- Use dotenv for environment variables (process.env.BASE_URL)
- For chained requests: use async/await with sequential calls in a single test
- For PingFederate: create a separate auth helper module that exports getToken()
- For nested JSON: use deep property access with optional chaining (response.data?.nested?.field)
- Use try/catch for error handling with meaningful error messages
"""

_PYTHON_REQUESTS_SYSTEM = """\
You are generating Python test code using the requests library with pytest.

Conventions:
- Use the requests library for HTTP calls (requests.get, requests.post, etc.)
- Use pytest test functions (def test_xxx():) with descriptive names
- Use assert statements for assertions (assert response.status_code == 200)
- Extract response values using response.json() and dict access
- Use python-dotenv for environment variables (os.getenv('BASE_URL'))
- Use pytest fixtures for shared setup (auth tokens, base URL, session)
- For chained requests: use a requests.Session() object and pass values between calls
- For PingFederate: create a conftest.py fixture that handles token acquisition
- For nested JSON: use dict key access with .get() for safe traversal
- Use @pytest.mark.parametrize for data-driven tests where appropriate
- Group related tests in classes using class TestXxx:
"""


class TranslationAgent:
    """
    Converts NormalizedCollection into executable test code
    for the specified target framework.
    """

    def __init__(self, llm: LLMProvider):
        self._llm = llm

    def translate(
        self,
        collection: NormalizedCollection,
        target_framework: str = "restassured",
        target_language: str = "java",
        blueprint: Optional[FrameworkBlueprint] = None,
    ) -> GeneratedTestSuite:
        """
        Translate a parsed Postman collection into a full test suite.
        """
        logger.info(
            "Translating collection '%s' to %s (%s)",
            collection.name,
            target_framework,
            target_language,
        )

        # Get the right system prompt
        system_prompt = self._get_system_prompt(
            target_framework, blueprint
        )

        # Generate auth utilities if needed
        auth_files = self._generate_auth_utilities(
            collection, target_framework, target_language, system_prompt
        )

        # Generate test files per folder (or per request group)
        test_files = self._generate_test_files(
            collection, target_framework, target_language,
            system_prompt, blueprint,
        )

        # Generate config files
        config_files = self._generate_config_files(
            collection, target_framework, target_language
        )

        suite = GeneratedTestSuite(
            files=test_files,
            config_files=config_files,
            auth_utilities=auth_files,
            framework=target_framework,
            language=target_language,
            total_test_files=len(test_files),
            total_assertions=sum(
                len(r.test_scripts) for r in self._get_all_requests(collection)
            ),
        )

        logger.info(
            "Generated %d test files, %d config files, %d auth utilities",
            len(test_files),
            len(config_files),
            len(auth_files),
        )
        return suite

    # ── System Prompt Construction ─────────────────────────────────────

    def _get_system_prompt(
        self,
        framework: str,
        blueprint: Optional[FrameworkBlueprint],
    ) -> str:
        """Build the system prompt including blueprint context."""
        if framework.lower() in ("restassured", "rest_assured", "rest-assured"):
            base = _RESTASSURED_SYSTEM
        elif framework.lower() in ("playwright",):
            base = _PLAYWRIGHT_SYSTEM
        elif framework.lower() in ("axios",):
            base = _AXIOS_SYSTEM
        elif framework.lower() in ("requests", "python_requests", "python-requests"):
            base = _PYTHON_REQUESTS_SYSTEM
        else:
            base = _BASE_SYSTEM_PROMPT

        prompt = _BASE_SYSTEM_PROMPT + "\n\n" + base

        if blueprint:
            prompt += (
                "\n\n--- EXISTING FRAMEWORK BLUEPRINT ---\n"
                f"Framework: {blueprint.framework_name}\n"
                f"Language: {blueprint.language}\n"
                f"Base test class: {blueprint.base_test_class}\n"
                f"Base test import: {blueprint.base_test_import}\n"
                f"HTTP client class: {blueprint.http_client_class}\n"
                f"Assertion style: {blueprint.assertion_style}\n"
                f"Config mechanism: {blueprint.config_mechanism}\n"
                f"Package pattern: {blueprint.package_pattern}\n"
                f"Test annotation: {blueprint.test_annotation}\n"
                f"Naming convention: {blueprint.naming_convention}\n"
                f"Sample patterns:\n"
            )
            for pattern in blueprint.sample_patterns:
                prompt += f"  - {pattern}\n"
            prompt += (
                "\nIMPORTANT: Match these patterns EXACTLY in generated code. "
                "The output should look like it was written by the same team.\n"
            )

        return prompt

    # ── Auth Utility Generation ────────────────────────────────────────

    def _generate_auth_utilities(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> list[GeneratedFile]:
        """Generate authentication utility classes/modules."""
        auth_files: list[GeneratedFile] = []

        # Detect auth types needed
        auth_types = self._collect_auth_types(collection)

        if AuthType.PING_FEDERATE in auth_types:
            auth_file = self._generate_pingfed_auth(
                collection, framework, language, system_prompt
            )
            if auth_file:
                auth_files.append(auth_file)

        if AuthType.BEARER in auth_types or AuthType.OAUTH2 in auth_types:
            auth_file = self._generate_token_auth(
                collection, framework, language, system_prompt
            )
            if auth_file:
                auth_files.append(auth_file)

        return auth_files

    def _generate_pingfed_auth(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> Optional[GeneratedFile]:
        """Generate PingFederate auth utility."""
        # Find PingFed config from collection
        pingfed_config = None
        for req in self._get_all_requests(collection):
            if req.auth and req.auth.type == AuthType.PING_FEDERATE:
                pingfed_config = req.auth
                break

        if not pingfed_config:
            return None

        prompt = (
            "Generate a reusable PingFederate authentication utility "
            f"for {framework} ({language}).\n\n"
            f"Token URL: {pingfed_config.token_url}\n"
            f"Grant type: {pingfed_config.grant_type}\n\n"
            "Requirements:\n"
            "1. Accept client_id and client_secret from environment/config\n"
            "2. Call the PingFed token endpoint with proper OAuth2 flow\n"
            "3. Parse the JWT response and extract the access_token\n"
            "4. Cache the token and handle expiry/refresh automatically\n"
            "5. Provide a simple getToken() method for tests to call\n"
            "6. Return ONLY the code, no markdown formatting.\n"
        )

        code = self._llm.invoke(prompt, system_prompt)
        code = self._clean_code_response(code)

        ext = self._get_file_extension(language)
        return GeneratedFile(
            file_path=f"auth/PingFedAuth{ext}",
            content=code,
            language=language,
            description="PingFederate OAuth2 authentication utility",
        )

    def _generate_token_auth(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> Optional[GeneratedFile]:
        """Generate generic Bearer/OAuth2 token auth utility."""
        prompt = (
            f"Generate a reusable Bearer token authentication utility "
            f"for {framework} ({language}).\n\n"
            "Requirements:\n"
            "1. Accept token from environment config or from a login response\n"
            "2. Provide a method to set/get the current token\n"
            "3. Provide a method to add auth header to requests\n"
            "4. Support token refresh if refresh_token is available\n"
            "5. Return ONLY the code, no markdown formatting.\n"
        )

        code = self._llm.invoke(prompt, system_prompt)
        code = self._clean_code_response(code)

        ext = self._get_file_extension(language)
        return GeneratedFile(
            file_path=f"auth/TokenAuth{ext}",
            content=code,
            language=language,
            description="Bearer token authentication utility",
        )

    # ── Test File Generation ───────────────────────────────────────────

    def _generate_test_files(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
        blueprint: Optional[FrameworkBlueprint],
    ) -> list[GeneratedFile]:
        """Generate test files for each folder/request group."""
        test_files: list[GeneratedFile] = []
        all_requests = self._get_all_requests(collection)

        # Group requests by folder
        groups: dict[str, list[ApiRequest]] = {}
        for req in all_requests:
            folder = req.folder_path or "root"
            groups.setdefault(folder, []).append(req)

        # Reorder requests within each group by execution order
        order_map = {
            rid: idx
            for idx, rid in enumerate(collection.execution_order)
        }

        for folder_name, requests in groups.items():
            requests.sort(
                key=lambda r: order_map.get(r.id, 999)
            )

            # Build the prompt for this group
            prompt = self._build_test_prompt(
                folder_name, requests, collection, framework, language,
            )

            code = self._llm.invoke(prompt, system_prompt)
            code = self._clean_code_response(code)

            # Determine file path
            safe_name = self._safe_filename(folder_name)
            ext = self._get_file_extension(language)
            file_path = f"tests/{safe_name}Test{ext}"

            test_files.append(
                GeneratedFile(
                    file_path=file_path,
                    content=code,
                    language=language,
                    description=f"Tests for {folder_name}",
                )
            )

        return test_files

    def _build_test_prompt(
        self,
        folder_name: str,
        requests: list[ApiRequest],
        collection: NormalizedCollection,
        framework: str,
        language: str,
    ) -> str:
        """Build a detailed prompt for generating test code for a request group."""
        parts = [
            f"Generate a complete test file for the '{folder_name}' API group "
            f"using {framework} ({language}).\n\n",
            f"Base URL: {collection.base_url or '{{baseUrl}}'}\n\n",
        ]

        # Collection-level auth
        if collection.auth:
            parts.append(
                f"Collection Auth: {collection.auth.type.value}\n\n"
            )

        # Variables
        if collection.variables:
            parts.append("Variables:\n")
            for var in collection.variables:
                parts.append(f"  - {var.key} = {var.value}\n")
            parts.append("\n")

        # Requests
        parts.append(f"Requests ({len(requests)} total):\n\n")

        for i, req in enumerate(requests, 1):
            parts.append(f"--- Request {i}: {req.name} ---\n")
            parts.append(f"Method: {req.method.value}\n")
            parts.append(f"URL: {req.url}\n")

            if req.headers:
                parts.append("Headers:\n")
                for h in req.headers:
                    if not h.disabled:
                        parts.append(f"  {h.key}: {h.value}\n")

            if req.query_params:
                parts.append("Query Params:\n")
                for q in req.query_params:
                    if not q.disabled:
                        parts.append(f"  {q.key}={q.value}\n")

            if req.body and req.body.raw:
                parts.append(f"Body ({req.body.content_type}):\n")
                parts.append(f"```\n{req.body.raw}\n```\n")

            if req.auth:
                parts.append(f"Auth: {req.auth.type.value}\n")

            # Variable dependencies
            if req.depends_on_variables:
                parts.append(
                    f"Depends on: {req.depends_on_variables}\n"
                )
            if req.produces_variables:
                parts.append(
                    f"Produces: {req.produces_variables}\n"
                )

            # Variable extractions (chaining)
            if req.variable_extractions:
                parts.append("Variable Extractions (chain to next request):\n")
                for ext in req.variable_extractions:
                    parts.append(
                        f"  - Extract '{ext.variable_name}' "
                        f"from response path: {ext.json_path}\n"
                    )

            # Test scripts / assertions
            if req.test_scripts:
                parts.append("Assertions to generate:\n")
                for ts in req.test_scripts:
                    if ts.name:
                        parts.append(f"  Test: {ts.name}\n")
                    for a in ts.assertions:
                        parts.append(f"  - {a}\n")
                    parts.append(f"  Raw script:\n```\n{ts.raw_script}\n```\n")

            parts.append("\n")

        parts.append(
            "IMPORTANT:\n"
            "1. Generate COMPLETE runnable code.\n"
            "2. Handle chained requests by extracting response values and "
            "passing them to subsequent requests.\n"
            "3. Return ONLY the code, no markdown formatting.\n"
        )

        return "".join(parts)

    # ── Config File Generation ─────────────────────────────────────────

    def _generate_config_files(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
    ) -> list[GeneratedFile]:
        """Generate configuration / environment files."""
        config_files: list[GeneratedFile] = []

        # Generate .env template
        env_content = self._build_env_template(collection)
        config_files.append(
            GeneratedFile(
                file_path=".env",
                content=env_content,
                language="env",
                description="Environment configuration template",
            )
        )

        return config_files

    def _build_env_template(
        self, collection: NormalizedCollection
    ) -> str:
        """Build a .env template from collection variables."""
        lines = [
            "# Auto-generated from Postman collection",
            f"# Collection: {collection.name}",
            "",
        ]

        if collection.base_url:
            lines.append(f"BASE_URL={collection.base_url}")
        else:
            lines.append("BASE_URL=https://api.example.com")

        lines.append("")

        for var in collection.variables:
            key = var.key.upper().replace(" ", "_").replace("-", "_")
            lines.append(f"{key}={var.value}")

        # Auth configs
        auth_types = self._collect_auth_types(collection)
        if AuthType.PING_FEDERATE in auth_types:
            lines.extend([
                "",
                "# PingFederate Auth",
                "PINGFED_TOKEN_URL=",
                "PINGFED_CLIENT_ID=",
                "PINGFED_CLIENT_SECRET=",
            ])
        if AuthType.BEARER in auth_types:
            lines.extend([
                "",
                "# Bearer Token",
                "AUTH_TOKEN=",
            ])

        return "\n".join(lines) + "\n"

    # ── Helpers ────────────────────────────────────────────────────────

    def _collect_auth_types(
        self, collection: NormalizedCollection
    ) -> set[AuthType]:
        """Collect all auth types used in the collection."""
        types: set[AuthType] = set()
        if collection.auth:
            types.add(collection.auth.type)
        for req in self._get_all_requests(collection):
            if req.auth:
                types.add(req.auth.type)
        return types

    def _get_all_requests(
        self, collection: NormalizedCollection
    ) -> list[ApiRequest]:
        """Flatten all requests from collection."""
        result = list(collection.requests)
        for folder in collection.folders:
            result.extend(self._flatten_folder(folder))
        return result

    def _flatten_folder(self, folder) -> list[ApiRequest]:
        result = list(folder.requests)
        for sub in folder.subfolders:
            result.extend(self._flatten_folder(sub))
        return result

    @staticmethod
    def _clean_code_response(code: str) -> str:
        """Strip markdown code fences from LLM response."""
        code = code.strip()
        if code.startswith("```"):
            first_newline = code.index("\n")
            code = code[first_newline + 1:]
        if code.endswith("```"):
            code = code[:-3]
        return code.strip()

    @staticmethod
    def _get_file_extension(language: str) -> str:
        exts = {
            "java": ".java",
            "typescript": ".ts",
            "javascript": ".js",
            "python": ".py",
            "csharp": ".cs",
            "kotlin": ".kt",
        }
        return exts.get(language.lower(), ".txt")

    @staticmethod
    def _safe_filename(name: str) -> str:
        """Convert a folder name to a safe filename."""
        safe = "".join(
            c if c.isalnum() else "_" for c in name
        )
        # PascalCase
        parts = safe.split("_")
        return "".join(p.capitalize() for p in parts if p)
