"""Runtime configuration, read from CBUS_MCP_* environment variables."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _split(value: object) -> object:
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return value


class Settings(BaseSettings):
    """All settings. ``UID``/``GID`` are read by docker-entrypoint.sh, not here."""

    model_config = SettingsConfigDict(env_prefix="CBUS_MCP_", extra="ignore")

    cgate_host: str = Field(min_length=1)
    cgate_port: int = Field(default=20023, ge=1, le=65535)
    cgate_project: str = Field(pattern=r"^[A-Za-z0-9_]{1,32}$")
    cgate_networks: Annotated[list[int], NoDecode] = Field(min_length=1)
    cgate_timeout_s: float = Field(default=10.0, gt=0)

    # Fail safe: writes must be enabled explicitly.
    read_only: bool = True
    # Opt-in: let the server itself issue `NET OPEN` when a configured network is closed.
    auto_open_network: bool = False

    transport: Literal["http", "stdio"] = "http"
    auth_token: SecretStr | None = None
    http_host: str = "0.0.0.0"  # noqa: S104 - container listener; exposure is controlled by k8s
    http_port: int = Field(default=8080, ge=1, le=65535)
    # Host headers accepted when DNS-rebinding protection is on. Empty turns it off, which is
    # acceptable because every /mcp request needs the bearer token.
    allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("cgate_networks", mode="before")
    @classmethod
    def _networks(cls, value: object) -> object:
        value = _split(value)
        if isinstance(value, list) and any(not 0 <= int(n) <= 255 for n in value):
            raise ValueError("network numbers must be 0-255")
        return value

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def _hosts(cls, value: object) -> object:
        return _split(value)

    @field_validator("transport", "log_level", mode="before")
    @classmethod
    def _case_insensitive(cls, value: object, info: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return (
                value.upper() if getattr(info, "field_name", "") == "log_level" else value.lower()
            )
        return value

    @model_validator(mode="after")
    def _token_required_for_http(self) -> Self:
        if self.transport == "http" and (
            self.auth_token is None or not self.auth_token.get_secret_value()
        ):
            raise ValueError("CBUS_MCP_AUTH_TOKEN is required when CBUS_MCP_TRANSPORT=http")
        return self
