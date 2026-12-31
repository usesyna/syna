from functools import lru_cache
from os import cpu_count
from pathlib import Path
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/src/syna/config.py -> repository root
ROOT_DIR = Path(__file__).resolve().parents[3]

DEV_SECRET_KEY = "change-me-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SYNA_",
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://syna:syna@localhost:5440/syna"
    # SQLAlchemy limits per process. One API and one worker use up to 40
    # connections combined. Budget separately for the job queue and realtime.
    db_pool_size: int = Field(default=10, gt=0)
    db_max_overflow: int = Field(default=20, ge=0)
    worker_db_pool_size: int = Field(default=5, gt=0)
    worker_db_max_overflow: int = Field(default=5, ge=0)
    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)
    public_base_url: str = "http://localhost:5180"
    # Time zone (`Europe/Rome`) of the workspaces that have not chosen their own.
    default_time_zone: str = "UTC"
    # Images of the maps, read by the browser of whoever opens one. Empty: no maps.
    map_tiles_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    map_attribution: str = "© OpenStreetMap contributors"
    # Where an address is looked up when a person asks (Nominatim or compatible). Empty: never.
    geocoder_url: str = "https://nominatim.openstreetmap.org/search"
    # Protects first-time setup. When empty, a token is generated and logged at startup.
    setup_token: SecretStr | None = None
    session_lifetime_days: int = Field(default=30, gt=0)
    invite_lifetime_days: int = Field(default=7, gt=0)
    # Days a deleted item stays in the trash before it is purged.
    trash_retention_days: int = Field(default=30, gt=0)
    cors_origins: Annotated[list[str], NoDecode] = []
    embedding_dimensions: int = Field(default=1536, gt=0)
    # Blob store of the local storage backend (attachments and files).
    storage_dir: Path = ROOT_DIR / "data" / "storage"
    upload_max_mb: int = Field(default=25, gt=0)
    # Text extraction of uploaded files: larger files and documents are stored
    # without text, and the text kept per file is cut at the character limit.
    extract_max_mb: int = Field(default=20, gt=0)
    extract_max_pages: int = Field(default=1000, gt=0)
    extract_max_chars: int = Field(default=1_000_000, gt=0)
    # Extraction runs in a separate process: stopped after this many seconds,
    # and limited to this much memory where the system enforces it (Linux).
    extract_timeout_seconds: float = Field(default=60, gt=0)
    extract_memory_mb: int = Field(default=1024, gt=0)
    # Reading scans and photos with Tesseract, one file at a time: the most scanned pages of a
    # file (0 turns it off), the seconds for a page and the minutes for a file.
    scan_max_pages: int = Field(default=200, ge=0)
    scan_page_seconds: float = Field(default=60, gt=0)
    scan_max_minutes: float = Field(default=60, gt=0)
    # Notion and Obsidian imports: size of the archive, number of files and
    # total size once unpacked.
    import_max_mb: int = Field(default=500, gt=0)
    import_max_files: int = Field(default=10_000, gt=0)
    import_max_unpacked_mb: int = Field(default=2000, gt=0)
    # An export of Slack has a file for each day of each channel.
    slack_import_max_files: int = Field(default=200_000, gt=0)
    # Imports of Confluence and Jira. An upload may be this large; a larger backup is left by
    # the operator in ``<atlassian_import_dir>/<workspace id>/``, where only the admins of that
    # workspace find it. Unset: uploads only.
    atlassian_import_max_mb: int = Field(default=4096, gt=0)
    atlassian_import_dir: Path | None = None
    # Where the index of a backup is kept while it is imported: about as large as its XML.
    atlassian_import_work_dir: Path = ROOT_DIR / "data" / "atlassian"
    atlassian_import_max_files: int = Field(default=5_000_000, gt=0)
    atlassian_import_max_unpacked_mb: int = Field(default=1_000_000, gt=0)
    # An attachment larger than this stays as its name (``upload_max_mb`` is for what people add).
    atlassian_import_max_attachment_mb: int = Field(default=1024, gt=0)
    # Processes that convert the texts of a backup while one writes them; 1: none besides it.
    atlassian_import_processes: int = Field(default=max(1, min(4, (cpu_count() or 1) - 1)), gt=0)
    # Workspace exports: how long a finished export can be downloaded, and the
    # largest export (content before compression).
    export_retention_hours: int = Field(default=24, gt=0)
    export_max_mb: int = Field(default=2048, gt=0)
    # Exports kept for download or being prepared, per person and per workspace.
    export_max_ready_per_person: int = Field(default=5, gt=0)
    export_max_ready_per_workspace: int = Field(default=20, gt=0)
    # `syna backup` runs pg_dump and pg_restore from PATH, or, when this is set (development
    # only), inside this Docker container of the database server (syna-db-1, for example).
    backup_docker_container: str | None = None
    # Collaborative documents (pages, whiteboards): the largest single update a client may
    # send, the largest stored document, and the messages per second one connection may send.
    realtime_max_update_bytes: int = Field(default=4 * 1024 * 1024, gt=0)
    realtime_max_document_bytes: int = Field(default=16 * 1024 * 1024, gt=0)
    realtime_max_messages_per_second: int = Field(default=200, gt=0)
    # Presence (cursors, selections): the largest state of one client, and how many
    # awareness clients one connection may announce while it is open.
    realtime_max_awareness_bytes: int = Field(default=64 * 1024, gt=0)
    realtime_max_awareness_clients: int = Field(default=4, gt=0)
    # Largest HTML page source, measured in UTF-8 bytes.
    html_page_max_bytes: int = Field(default=1024 * 1024, gt=0)
    # Largest request body accepted outside the upload routes.
    request_max_mb: int = Field(default=8, gt=0)
    # Hosts and CIDR ranges a workspace may point a model endpoint at although they
    # are not public (a model server on this machine or the LAN), over http too.
    llm_allowed_hosts: Annotated[list[str], NoDecode] = []
    # The same for the identity providers of single sign-on (one on the LAN), but the issuer
    # must still be https: plain http is accepted only for localhost.
    oidc_allowed_hosts: Annotated[list[str], NoDecode] = []
    # The same for the sources of connections (an internal Jira, a GitHub Enterprise Server).
    connector_allowed_hosts: Annotated[list[str], NoDecode] = []
    # The same for the addresses bots receive their events at (a bot on this machine or the LAN).
    bot_allowed_hosts: Annotated[list[str], NoDecode] = []
    # The same for the other Syna servers people link to this one (one on the LAN, or on this
    # machine for a test). Any other linked server is reached over https at public addresses.
    linked_allowed_hosts: Annotated[list[str], NoDecode] = []
    # Lets workspaces publish pages with public links; false forbids them on the instance.
    public_links_enabled: bool = True
    # Synced blocks (one block shown and edited on several pages). While off, their endpoints
    # answer 404 and the editor cannot insert them; the ones already in pages are kept.
    synced_blocks_enabled: bool = True
    # Requests one access token may send to the MCP server per minute.
    mcp_rate_limit_per_minute: int = Field(default=120, gt=0)
    # Custom emoji one workspace may have at most (every client loads the whole list).
    custom_emoji_max_per_workspace: int = Field(default=500, gt=0)
    # Outgoing e-mail. Without a host, e-mail is off and nothing is ever sent.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, gt=0, lt=65536)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    # starttls (usually port 587), tls (implicit, usually 465) or none (a relay on the LAN).
    smtp_tls: Literal["starttls", "tls", "none"] = "starttls"
    # The From address; defaults to Syna <no-reply@<host of SYNA_PUBLIC_BASE_URL>>.
    smtp_sender: str | None = None
    smtp_timeout_seconds: float = Field(default=20, gt=0)
    # Capture by e-mail (``syna.capture.inbound``). The domain of the capture addresses,
    # capture+<token>@<domain>; without it nobody has an address and inbound mail is refused.
    capture_mail_domain: str | None = None
    # A provider that posts each message as raw MIME authenticates with this secret, as a
    # Bearer token or the password of basic authentication.
    capture_mail_webhook_secret: SecretStr | None = None
    # Whose Authentication-Results are believed (RFC 8601 authserv-id, such as
    # mx.example.com); without it the topmost header is read. A relay posting to the webhook
    # must add its own results, or remove those the sender wrote.
    capture_mail_authserv_id: str | None = None
    # Mail that carries no authentication results at all is refused unless this is off.
    capture_mail_require_authentication: bool = True
    # Resend inbound: the signing secret of the webhook (whsec_...) and an API key that may
    # read received mail.
    capture_mail_resend_signing_secret: SecretStr | None = None
    capture_mail_resend_api_key: SecretStr | None = None
    # A mailbox the worker polls over IMAP, read-only, for mail sent to capture addresses.
    capture_mail_imap_host: str | None = None
    capture_mail_imap_port: int = Field(default=993, gt=0, lt=65536)
    capture_mail_imap_security: Literal["ssl", "starttls", "none"] = "ssl"
    capture_mail_imap_username: str | None = None
    capture_mail_imap_password: SecretStr | None = None
    capture_mail_imap_folder: str = "INBOX"
    # Push notifications (Web Push): the application server key pair, from `syna push keys`,
    # and a contact for the push services (mailto: or https:). Without the keys, Syna makes a
    # pair when an instance admin turns push on.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str | None = None
    # Push services allowed besides those of the major browsers: host names, or suffixes
    # starting with a dot. Names listed here may also be on a private network.
    push_service_hosts: Annotated[list[str], NoDecode] = []
    # The push service of the Syna app for phones (``relay/``), which hands encrypted
    # notifications to Apple and Google. Empty: the app gets none from this server.
    push_relay_url: str = "https://push.usesyna.com"
    # Google sign-in of people (``syna.google``): the OAuth client of the instance, from the
    # Google Cloud console, whose redirect URI is <public base URL>/api/v1/google/callback.
    # Without both values Google sign-in and Google Meet calls are off.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    @field_validator("default_time_zone")
    @classmethod
    def _known_time_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone") from None
        return value

    @field_validator(
        "cors_origins",
        "llm_allowed_hosts",
        "oidc_allowed_hosts",
        "connector_allowed_hosts",
        "push_service_hosts",
        "bot_allowed_hosts",
        "linked_allowed_hosts",
        mode="before",
    )
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _reject_dev_secret_over_https(self) -> Self:
        if self.secure_cookies and self.secret_key.get_secret_value() == DEV_SECRET_KEY:
            raise ValueError("SYNA_SECRET_KEY must be set when SYNA_PUBLIC_BASE_URL is https")
        return self

    @property
    def secure_cookies(self) -> bool:
        return self.public_base_url.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
