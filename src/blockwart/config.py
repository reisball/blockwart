from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url
from sqlalchemy.exc import ArgumentError


def postgres_url(url: str) -> str:
    """Validate before opening an engine; never include connection details in errors."""
    try:
        parsed = make_url(url)
        if parsed.drivername in {"postgresql", "postgresql+psycopg2"} and parsed.database:
            return url
    except (ArgumentError, ValueError):
        pass
    raise PydanticCustomError(
        "configure_postgresql",
        "Set BLOCKWART_DATABASE_URL to a named PostgreSQL database; "
        "use blockwart-db migrate-graph for existing catalogs"
    ) from None


MONITORING_LEASE_SAFETY_MARGIN_MS = 1000
RELEASE_MONITORING_MAX_RESPONSE_BYTES = 512 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BLOCKWART_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    mcp_http_host: str = Field(
        default="",
        pattern=r"^(?:[a-zA-Z0-9.-]+(?::[0-9]{1,5})?)?$",
        max_length=259,
        description="Exact Host header for Streamable HTTP at /mcp. Empty disables it.",
    )
    safe_url: str = ""
    safe_auth_file: str = ""

    env: str = "dev"
    build_revision: str = Field(
        default="unknown",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._+-]+$",
        description="Build or Git revision exposed by health endpoints.",
    )
    # Offline tools and schema-only callers do not require a live catalog URL.
    database_url: str = Field(default="", repr=False)
    sqlite_busy_timeout_ms: str | None = Field(default=None, exclude=True, repr=False)
    sqlite_wal_enabled: str | None = Field(default=None, exclude=True, repr=False)

    @model_validator(mode="after")
    def validate_database(self) -> "Settings":
        if self.sqlite_busy_timeout_ms is not None or self.sqlite_wal_enabled is not None:
            raise PydanticCustomError(
                "configure_postgresql",
                "Remove BLOCKWART_SQLITE_BUSY_TIMEOUT_MS and BLOCKWART_SQLITE_WAL_ENABLED; "
                "only PostgreSQL is supported"
            )
        if self.database_url:
            postgres_url(self.database_url)
        return self

    secret_reference: str = Field(
        default="local-dev-placeholder",
        description="Reference label only; never a secret value.",
    )
    schema_overrides_path: str = Field(
        default="",
        description="Optional JSON file for UI schema metadata overrides.",
    )
    auth_session_ttl_seconds: int = Field(
        default=3600,
        ge=300,
        le=3600,
        description="Absolute lifetime of an authenticated browser session.",
    )
    auth_remember_session_ttl_seconds: int = Field(
        default=2592000,
        ge=86400,
        le=7776000,
        description=(
            "Absolute lifetime of a browser session issued with the opt-in "
            "'keep me signed in' choice. Server-selected and never sliding."
        ),
    )
    auth_login_challenge_ttl_seconds: int = Field(
        default=600,
        ge=60,
        le=3600,
        description="Lifetime of a one-time pre-authentication CSRF challenge.",
    )
    auth_login_rate_window_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Fixed window for per-process login and challenge throttles.",
    )
    auth_login_source_attempt_limit: int = Field(
        default=10,
        ge=1,
        le=1000,
        description="Password attempts accepted per source and rate window.",
    )
    auth_login_account_attempt_limit: int = Field(
        default=5,
        ge=1,
        le=1000,
        description="Password attempts accepted per account fingerprint and rate window.",
    )
    auth_login_global_attempt_limit: int = Field(
        default=60,
        ge=1,
        le=10000,
        description="Password attempts accepted by one app process and rate window.",
    )
    auth_login_source_challenge_limit: int = Field(
        default=30,
        ge=1,
        le=10000,
        description="Login challenges issued per source and rate window.",
    )
    auth_login_global_challenge_limit: int = Field(
        default=120,
        ge=1,
        le=100000,
        description="Login challenges issued by one app process and rate window.",
    )
    auth_password_max_concurrency: int = Field(
        default=2,
        ge=1,
        le=16,
        description="Maximum concurrent Argon2 password checks per app process.",
    )
    auth_security_event_retention_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        description="Maximum age of retained security events.",
    )
    auth_security_event_max_rows: int = Field(
        default=100000,
        ge=1000,
        le=10000000,
        description="Maximum retained security-event rows after periodic pruning.",
    )
    auth_service_token_rate_window_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Shared fixed window for failed service-token authentication.",
    )
    auth_service_token_global_failure_limit: int = Field(
        default=300,
        ge=1,
        le=100000,
        description="Failed service-token attempts accepted globally per window.",
    )
    auth_service_token_source_failure_limit: int = Field(
        default=30,
        ge=1,
        le=10000,
        description="Failed service-token attempts accepted per source per window.",
    )
    auth_service_token_fingerprint_failure_limit: int = Field(
        default=10,
        ge=1,
        le=1000,
        description="Failed attempts accepted per opaque-token fingerprint per window.",
    )
    auth_service_token_failure_bucket_max_rows: int = Field(
        default=10000,
        ge=100,
        le=1000000,
        description="Maximum retained shared service-token failure buckets.",
    )
    auth_service_token_failure_bucket_prune_interval_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Amortized request-path interval for pruning failure buckets.",
    )
    auth_trusted_proxy_cidrs: str = Field(
        default="",
        max_length=4096,
        description="Comma-separated proxy IP networks trusted to supply one forwarded source.",
    )
    idempotency_ttl_seconds: int = Field(
        default=86400,
        ge=300,
        le=604800,
        description="Retention and replay window for create-command idempotency keys.",
    )
    project_github_sync_enabled: bool = Field(
        default=False,
        description="Allow explicit opt-in GET-only project GitHub observations.",
    )
    project_github_credential_files: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Operator-approved project-instance/repository-record/GitHub-id/"
            "credential-reference to protected token-file mapping."
        ),
    )
    monitoring_poller_enabled: bool = Field(
        default=False,
        description="Whether this deployment may run built-in service health checks.",
    )
    monitoring_default_interval_seconds: int = Field(
        default=300,
        ge=60,
        le=86400,
        description="Server-wide check interval for services without an override.",
    )
    monitoring_allowed_target_networks: str = Field(
        default="",
        max_length=4096,
        description=(
            "Comma-separated IP networks allowed by the monitoring CIDR policy."
        ),
    )
    monitoring_allowed_target_ports: str = Field(
        default="80,443",
        max_length=1024,
        description="Comma-separated ports allowed by the monitoring CIDR policy.",
    )
    monitoring_allowed_target_hosts: str = Field(
        default="",
        max_length=4096,
        description=(
            "Comma-separated exact DNS hostname:port pairs for built-in HTTP(S) checks "
            "to public addresses."
        ),
    )
    monitoring_connect_timeout_ms: int = Field(
        default=2000,
        ge=100,
        le=15000,
        description="Maximum time one health check may spend connecting.",
    )
    monitoring_total_timeout_ms: int = Field(
        default=5000,
        ge=200,
        le=30000,
        description="Maximum total time one health check may take.",
    )
    monitoring_max_response_bytes: int = Field(
        default=65536,
        ge=1024,
        le=1048576,
        description=(
            "Maximum declared response-body size accepted; the response body "
            "is never read or stored."
        ),
    )
    monitoring_max_checks_per_run: int = Field(
        default=20,
        ge=1,
        le=1000,
        description="Maximum due checks one scheduler run may claim.",
    )
    monitoring_max_concurrent_checks: int = Field(
        default=4,
        ge=1,
        le=32,
        description="Maximum health checks executed in parallel by one process.",
    )
    monitoring_lease_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Lifetime of one database-backed check lease.",
    )
    monitoring_jitter_seconds: int = Field(
        default=30,
        ge=0,
        le=3600,
        description="Maximum random delay added when a check is scheduled.",
    )
    monitoring_poll_interval_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="How often each web process looks for due database leases.",
    )
    monitoring_gatus_sources: str = Field(
        default="",
        max_length=4096,
        description=(
            "Comma-separated name=status-url bindings for Gatus pull sources. "
            "Catalog data may only name one of these identities; it can never "
            "choose a URL. Empty denies every Gatus check."
        ),
    )
    monitoring_gatus_credential_files: str = Field(
        default="",
        max_length=4096,
        description=(
            "Comma-separated name=file bindings. The file holds one API token "
            "for exactly that Gatus source and is read at check time; the "
            "value is never stored, projected, or logged. Never a token value."
        ),
    )
    release_monitoring_enabled: bool = Field(
        default=False,
        description=(
            "Master switch for outbound public GitHub release checks, including "
            "authorized manual checks. Disabled by default."
        ),
    )
    release_monitoring_poller_enabled: bool = Field(
        default=False,
        description="Whether this deployment schedules periodic release checks.",
    )
    release_monitoring_default_interval_seconds: int = Field(
        default=86400,
        ge=3600,
        le=604800,
        description="Daily-by-default release check interval without a service override.",
    )
    release_monitoring_connect_timeout_ms: int = Field(default=2000, ge=100, le=15000)
    release_monitoring_total_timeout_ms: int = Field(default=5000, ge=200, le=30000)
    release_monitoring_max_response_bytes: int = Field(
        default=RELEASE_MONITORING_MAX_RESPONSE_BYTES,
        ge=1024,
        le=RELEASE_MONITORING_MAX_RESPONSE_BYTES,
        description="Maximum GitHub latest-release response body accepted.",
    )
    release_monitoring_max_checks_per_run: int = Field(default=10, ge=1, le=100)
    release_monitoring_lease_seconds: int = Field(default=60, ge=10, le=3600)
    release_monitoring_jitter_seconds: int = Field(default=3600, ge=0, le=21600)
    release_monitoring_poll_interval_seconds: int = Field(default=30, ge=5, le=300)

    @model_validator(mode="after")
    def validate_monitoring_time_bounds(self) -> "Settings":
        if self.monitoring_connect_timeout_ms > self.monitoring_total_timeout_ms:
            raise PydanticCustomError(
                "monitoring_bounds", "monitoring connect timeout must not exceed total timeout"
            )
        if (
            self.monitoring_lease_seconds * 1000
            < self.monitoring_total_timeout_ms + MONITORING_LEASE_SAFETY_MARGIN_MS
        ):
            raise PydanticCustomError(
                "monitoring_bounds",
                "monitoring lease must cover the total probe timeout and acquisition safety margin"
            )
        from blockwart.domain.monitoring_policy import (
            MonitoringPolicyError,
            parse_target_policy,
        )

        try:
            parse_target_policy(
                allowed_networks=self.monitoring_allowed_target_networks,
                allowed_ports=self.monitoring_allowed_target_ports,
                allowed_hosts=self.monitoring_allowed_target_hosts,
            )
        except MonitoringPolicyError as exc:
            raise ValueError("monitoring target policy is invalid") from exc
        return self

    @model_validator(mode="after")
    def validate_monitoring_pull_sources(self) -> "Settings":
        """Fail closed at startup on an unusable Gatus source binding.

        A deployment that cannot say exactly which host each source identity
        resolves to must not start and then guess.
        """

        from blockwart.domain.monitoring_sources import (
            MonitoringSourceError,
            parse_monitoring_pull_sources,
        )

        try:
            parse_monitoring_pull_sources(
                sources=self.monitoring_gatus_sources,
                credential_files=self.monitoring_gatus_credential_files,
            )
        except MonitoringSourceError as exc:
            # The registry error names the identity and the broken rule only,
            # never a URL, host, path, or credential.
            raise ValueError(f"monitoring gatus sources are invalid: {exc}") from exc
        return self

    @model_validator(mode="after")
    def validate_release_monitoring_bounds(self) -> "Settings":
        if self.release_monitoring_connect_timeout_ms > self.release_monitoring_total_timeout_ms:
            raise ValueError("release monitoring connect timeout must not exceed total timeout")
        if (
            self.release_monitoring_lease_seconds * 1000
            < self.release_monitoring_total_timeout_ms + MONITORING_LEASE_SAFETY_MARGIN_MS
        ):
            raise ValueError("release monitoring lease must cover total timeout and safety margin")
        if self.release_monitoring_poller_enabled and not self.release_monitoring_enabled:
            raise ValueError(
                "release monitoring poller requires the release monitoring master switch"
            )
        return self


def get_settings() -> Settings:
    return Settings()
