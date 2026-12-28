"""Strict, credential-free local configuration for a single SDK client."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    """Use an existing local file unless creation is explicitly requested at open."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )
    path: Path = Field(repr=False)
    timeout_ms: int = Field(default=2000, ge=0, le=30_000)
    lease_seconds: int = Field(default=120, ge=1, le=3600)
    batch_size: int = Field(default=100, ge=1, le=100)
