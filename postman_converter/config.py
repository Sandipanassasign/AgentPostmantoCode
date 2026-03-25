"""
Configuration manager for the Postman to Automation Converter Agent.
Handles dual-provider LLM configuration (Amazon Bedrock + Azure OpenAI).
"""

import os
from dataclasses import dataclass, field
from typing import Optional
from dotenv import load_dotenv


@dataclass
class BedrockConfig:
    """Amazon Bedrock configuration."""
    access_key_id: str = ""
    secret_access_key: str = ""
    region: str = "us-east-1"
    model_id: str = "anthropic.claude-3-sonnet-20240229-v1:0"


@dataclass
class AzureOpenAIConfig:
    """Azure OpenAI configuration."""
    endpoint: str = ""
    api_key: str = ""
    deployment: str = "gpt-4o"
    api_version: str = "2024-02-01"


@dataclass
class AgentConfig:
    """Top-level agent configuration."""
    llm_provider: str = "bedrock"  # "bedrock" or "azure_openai"
    bedrock: BedrockConfig = field(default_factory=BedrockConfig)
    azure_openai: AzureOpenAIConfig = field(default_factory=AzureOpenAIConfig)
    postman_api_key: Optional[str] = None
    max_review_iterations: int = 3
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env_path: Optional[str] = None) -> "AgentConfig":
        """
        Load configuration from a .env file or environment variables.
        Bedrock is primary, Azure OpenAI is secondary.
        """
        if env_path:
            load_dotenv(env_path)
        else:
            load_dotenv()

        bedrock = BedrockConfig(
            access_key_id=os.getenv("AWS_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", ""),
            region=os.getenv("AWS_REGION", "us-east-1"),
            model_id=os.getenv(
                "BEDROCK_MODEL_ID",
                "anthropic.claude-3-sonnet-20240229-v1:0"
            ),
        )

        azure = AzureOpenAIConfig(
            endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
            api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
            deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-01"),
        )

        return cls(
            llm_provider=os.getenv("LLM_PROVIDER", "bedrock"),
            bedrock=bedrock,
            azure_openai=azure,
            postman_api_key=os.getenv("POSTMAN_API_KEY"),
            max_review_iterations=int(
                os.getenv("MAX_REVIEW_ITERATIONS", "3")
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
        )

    def validate(self) -> list[str]:
        """Validate the configuration and return a list of errors."""
        errors = []
        if self.llm_provider == "bedrock":
            if not self.bedrock.access_key_id:
                errors.append("AWS_ACCESS_KEY_ID is required for Bedrock")
            if not self.bedrock.secret_access_key:
                errors.append("AWS_SECRET_ACCESS_KEY is required for Bedrock")
        elif self.llm_provider == "azure_openai":
            if not self.azure_openai.endpoint:
                errors.append("AZURE_OPENAI_ENDPOINT is required")
            if not self.azure_openai.api_key:
                errors.append("AZURE_OPENAI_API_KEY is required")
        else:
            errors.append(
                f"Invalid LLM_PROVIDER: '{self.llm_provider}'. "
                "Must be 'bedrock' or 'azure_openai'"
            )
        return errors
