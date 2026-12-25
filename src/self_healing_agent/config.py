from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    llm_provider: Literal["api", "local", "replay"] = "replay"
    llm_model_name: str = ""
    llm_max_tokens: int | None = Field(None, ge=1, le=8192)
    llm_reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    llm_timeout: float = Field(10, gt=0, le=44)
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    decoding: Literal["schema", "gbnf", "ollama"] = "schema"
    expected_revision: str | None = None
    target_root: Path = Path("target")
    opa_url: str = "http://127.0.0.1:8181"
    webhook_secret: SecretStr = SecretStr("")
    audit: Path = Path("docs/prompt_logs/runtime_agent_audit_log.jsonl")
    attempts: int = Field(3, ge=1, le=3)
    deadline: float = Field(44, gt=0, le=44)
    # Opt-in offline repository evaluation only. The CI deadline stays capped at 44s.
    repository_mode: bool = False
    repository_focus: tuple[str, str] | None = None

    @property
    def run_budget(self) -> float:
        return 420.0 if self.repository_mode else self.deadline

    publish: bool = False
    github_repo: str = ""
    github_token: SecretStr = SecretStr("")
    base_branch: str = "main"
    input_usd_per_million: float | None = Field(None, ge=0)
    output_usd_per_million: float | None = Field(None, ge=0)
