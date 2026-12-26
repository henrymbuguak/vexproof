"""Runtime settings, read from environment variables and an optional .env file."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from vexproof import __version__


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", frozen=True
    )

    cache_dir: Path = Field(default=Path(".vexproof-cache"), alias="VEXPROOF_CACHE_DIR")
    state_dir: Path = Field(
        default=Path(".vexproof"),
        alias="VEXPROOF_STATE_DIR",
        description="Records that cannot be rebuilt, such as approvals; never safe to delete "
        "like the cache",
    )
    http_timeout_s: float = Field(default=20.0, gt=0, alias="VEXPROOF_HTTP_TIMEOUT_S")
    osv_url: str = Field(default="https://api.osv.dev", alias="VEXPROOF_OSV_URL")
    kev_url: str = Field(
        default=(
            "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
        ),
        alias="VEXPROOF_KEV_URL",
    )
    epss_url: str = Field(default="https://api.first.org/data/v1/epss", alias="VEXPROOF_EPSS_URL")
    pypi_url: str = Field(default="https://pypi.org", alias="VEXPROOF_PYPI_URL")
    max_download_mb: int = Field(default=150, gt=0, alias="VEXPROOF_MAX_DOWNLOAD_MB")
    workers: int = Field(default=8, ge=1, le=32, alias="VEXPROOF_WORKERS")
    resolve: bool = Field(
        default=True,
        alias="VEXPROOF_RESOLVE",
        description="Resolve requirements to every package pip would install as of the commit's "
        "day (ADR 0024); off, the inventory is Syft's and the exact pins only",
    )
    # Claude is the default, but nothing is sent to it until a model is asked for: by choosing one
    # here, or with `--model`. The SDK finds its own credentials. MODEL_API_KEY is for the
    # OpenAI-compatible endpoints ("responses" and "chat"), which only pick functions (ADR 0026).
    model_api_key: SecretStr | None = Field(default=None, alias="MODEL_API_KEY")
    model_base_url: str = Field(default="https://api.meta.ai/v1", alias="VEXPROOF_MODEL_BASE_URL")
    model: str = Field(default="claude-haiku-5-5", alias="VEXPROOF_MODEL")
    model_api: Literal["responses", "chat", "anthropic"] = Field(
        default="anthropic", alias="VEXPROOF_MODEL_API"
    )
    # Claude only: how hard the model thinks (None: the model's default), and whether a refused
    # request is retried on the server's fallback model
    model_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = Field(
        default=None, alias="VEXPROOF_MODEL_EFFORT"
    )
    # path review's own model and effort (ADR 0018); unset, it uses VEXPROOF_MODEL and its effort,
    # or Claude Sonnet 5.5 if that is unset too
    trace_model: str | None = Field(default=None, alias="VEXPROOF_TRACE_MODEL")
    trace_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = Field(
        default=None, alias="VEXPROOF_TRACE_EFFORT"
    )
    model_fallbacks: bool = Field(default=True, alias="VEXPROOF_MODEL_FALLBACKS")
    model_mode: Literal["cache", "replay", "live"] = Field(
        default="cache", alias="VEXPROOF_MODEL_MODE"
    )
    model_max_tokens: int = Field(default=1_000_000, gt=0, alias="VEXPROOF_MODEL_MAX_TOKENS")
    mcp_max_tokens: int = Field(
        default=500_000,
        gt=0,
        alias="VEXPROOF_MCP_MAX_TOKENS",
        description="Model tokens an MCP client can spend through one server process, over all "
        "scans that ask for a model and all investigations",
    )
    # caps on each target's trace loop (one target at a time, in report order)
    trace_max_turns: int = Field(default=12, gt=0, alias="VEXPROOF_TRACE_MAX_TURNS")
    trace_max_input_tokens: int = Field(
        default=150_000, gt=0, alias="VEXPROOF_TRACE_MAX_INPUT_TOKENS"
    )
    trace_max_seconds: float = Field(default=300.0, gt=0, alias="VEXPROOF_TRACE_MAX_SECONDS")
    trace_investigate: bool = Field(
        default=False,
        alias="VEXPROOF_TRACE_INVESTIGATE",
        description="Let the model investigate targets with no candidate path. Off by default: "
        "on the tuning set 106 investigations cost money and changed no verdict (ADR 0028)",
    )
    model_timeout_s: float = Field(default=120.0, gt=0, alias="VEXPROOF_MODEL_TIMEOUT_S")
    model_workers: int = Field(default=4, ge=1, le=32, alias="VEXPROOF_MODEL_WORKERS")
    localhost_alias: str | None = Field(
        default=None,
        alias="VEXPROOF_LOCALHOST_ALIAS",
        description="Inside a container, the name of the host computer (host.docker.internal), so "
        "a model server configured at localhost, such as Ollama, is still found",
    )
    price_input_per_m: float | None = Field(default=None, ge=0, alias="VEXPROOF_PRICE_INPUT_PER_M")
    price_output_per_m: float | None = Field(
        default=None, ge=0, alias="VEXPROOF_PRICE_OUTPUT_PER_M"
    )

    @property
    def scans_dir(self) -> Path:
        """Finished scans by id, shared by the web app and the MCP server."""
        return self.cache_dir / "web"

    @property
    def approvals_path(self) -> Path:
        return self.state_dir / "approvals.sqlite3"

    @property
    def user_agent(self) -> str:
        return f"vexproof/{__version__} (+https://github.com/henrymbuguak/vexproof)"
