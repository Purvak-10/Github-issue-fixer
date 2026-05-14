"""Application configuration loaded from environment variables."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Store all runtime settings in one small Pydantic object."""

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        str_strip_whitespace=True,
    )

    github_token: str = Field(default="", validation_alias="GITHUB_TOKEN")
    github_app_id: int = Field(default=0, validation_alias="GITHUB_APP_ID")
    github_app_installation_id: int = Field(default=0, validation_alias="GITHUB_APP_INSTALLATION_ID")
    github_app_private_key_path: str = Field(default="", validation_alias="GITHUB_APP_PRIVATE_KEY_PATH")

    ollama_model: str = Field(default="llama3.2:1b", validation_alias="OLLAMA_MODEL")
    ollama_base_url: str = Field(default="http://localhost:11434", validation_alias="OLLAMA_BASE_URL")
    ollama_request_timeout_seconds: int = Field(
        default=300,
        validation_alias="OLLAMA_REQUEST_TIMEOUT_SECONDS",
    )

    workspace_dir: str = Field(default="./workspace", validation_alias="WORKSPACE_DIR")
    git_user_name: str = Field(default="github-issue-fixer", validation_alias="GIT_USER_NAME")
    git_user_email: str = Field(default="github-issue-fixer@localhost", validation_alias="GIT_USER_EMAIL")

    auto_create_branch: bool = Field(default=True, validation_alias="AUTO_CREATE_BRANCH")
    auto_commit: bool = Field(default=False, validation_alias="AUTO_COMMIT")
    max_fix_attempts: int = Field(default=5, validation_alias="MAX_FIX_ATTEMPTS")

# Load settings once so every module can share the same configuration.
settings = Settings()
