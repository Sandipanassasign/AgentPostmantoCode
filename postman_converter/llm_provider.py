"""
LLM Provider abstraction — provider-agnostic interface for
Amazon Bedrock (primary) and Azure OpenAI (secondary).
Switch providers by changing LLM_PROVIDER in .env.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from postman_converter.config import AgentConfig

logger = logging.getLogger(__name__)


class LLMProvider:
    """
    Unified interface for LLM calls.
    Supports Amazon Bedrock and Azure OpenAI.
    """

    def __init__(self, config: AgentConfig):
        self.config = config
        self._client = None
        self._provider = config.llm_provider
        self._initialize()

    def _initialize(self) -> None:
        """Initialize the appropriate LLM client based on config."""
        if self._provider == "bedrock":
            self._init_bedrock()
        elif self._provider == "azure_openai":
            self._init_azure_openai()
        else:
            raise ValueError(
                f"Unsupported LLM provider: {self._provider}. "
                "Use 'bedrock' or 'azure_openai'."
            )

    def _init_bedrock(self) -> None:
        """Initialize Amazon Bedrock client via LangChain."""
        try:
            from langchain_aws import ChatBedrock
            import boto3

            bedrock_cfg = self.config.bedrock
            session = boto3.Session(
                aws_access_key_id=bedrock_cfg.access_key_id,
                aws_secret_access_key=bedrock_cfg.secret_access_key,
                region_name=bedrock_cfg.region,
            )
            bedrock_runtime = session.client("bedrock-runtime")

            self._client = ChatBedrock(
                client=bedrock_runtime,
                model_id=bedrock_cfg.model_id,
                model_kwargs={
                    "temperature": 0.2,
                    "max_tokens": 4096,
                },
            )
            logger.info(
                "Bedrock initialized: model=%s, region=%s",
                bedrock_cfg.model_id,
                bedrock_cfg.region,
            )
        except ImportError as e:
            raise ImportError(
                "Amazon Bedrock requires 'boto3' and 'langchain-aws'. "
                "Install them: pip install boto3 langchain-aws"
            ) from e

    def _init_azure_openai(self) -> None:
        """Initialize Azure OpenAI client via LangChain."""
        try:
            from langchain_openai import AzureChatOpenAI

            azure_cfg = self.config.azure_openai
            self._client = AzureChatOpenAI(
                azure_endpoint=azure_cfg.endpoint,
                api_key=azure_cfg.api_key,
                azure_deployment=azure_cfg.deployment,
                api_version=azure_cfg.api_version,
                temperature=0.2,
                max_tokens=4096,
            )
            logger.info(
                "Azure OpenAI initialized: deployment=%s",
                azure_cfg.deployment,
            )
        except ImportError as e:
            raise ImportError(
                "Azure OpenAI requires 'langchain-openai'. "
                "Install it: pip install langchain-openai"
            ) from e

    def invoke(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        """
        Send a prompt to the LLM and return the response text.
        Optionally include a system prompt for role/context setting.
        """
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=prompt))

        try:
            response = self._client.invoke(messages)
            return response.content
        except Exception as e:
            logger.error("LLM invocation failed: %s", str(e))
            raise

    def invoke_structured(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
    ) -> dict:
        """
        Send a prompt and attempt to parse the response as JSON.
        Useful for structured code generation outputs.
        """
        raw = self.invoke(prompt, system_prompt)

        # Try to extract JSON from markdown code blocks
        if "```json" in raw:
            start = raw.index("```json") + 7
            end = raw.index("```", start)
            raw = raw[start:end].strip()
        elif "```" in raw:
            start = raw.index("```") + 3
            # Skip optional language identifier on the same line
            newline = raw.index("\n", start)
            start = newline + 1
            end = raw.index("```", start)
            raw = raw[start:end].strip()

        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning(
                "Failed to parse LLM response as JSON, "
                "returning raw string wrapped in dict"
            )
            return {"raw_response": raw}

    @property
    def provider_name(self) -> str:
        return self._provider
