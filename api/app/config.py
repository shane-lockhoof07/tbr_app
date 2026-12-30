from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven configuration."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # One SQLite file, on a volume the API pod owns. The default suits local
    # development; containers set DATABASE_URL to a path on their data volume.
    database_url: str = "sqlite+aiosqlite:///./data/tbr.db"

    # Photos uploaded in the app (services/uploads.py). Empty: an `uploads`
    # directory beside the database.
    upload_dir: str = ""

    cors_origins: str = "http://localhost:5173"

    # --- Sessions ---
    # Secure cookies need HTTPS. Only local HTTP development turns this off.
    cookie_secure: bool = True
    session_ttl_days: int = 30  # absolute lifetime
    session_idle_days: int = 14  # signed out after this long unused
    # How many reverse proxies in front of the API append to X-Forwarded-For.
    # 0 trusts none of it (the client address is the socket peer). Behind the
    # ingress and the frontend nginx it is 2. Setting it higher than the real
    # number lets clients choose their own address for rate limiting.
    forwarded_hops: int = 0

    # Public demo mode (app/demo.py): synthetic data, canned AI, nightly reset.
    demo: bool = Field(default=False, validation_alias=AliasChoices("TBR_DEMO", "DEMO"))
    demo_reset_at: str = "04:00"  # UTC

    # The background Immich poller. Off for tests and the public demo.
    ingest_enabled: bool = True

    # --- Overnight refinement (fast-then-refine) ---
    # Jobs run inside this local-time window, or once past their deadline.
    refine_window: str = "01:00-06:00"
    refine_deadline_hours: int = 48
    # IANA name, e.g. America/Chicago. Only used to place the window.
    timezone: str = "UTC"
    # The in-process job worker. Off for tests and the public demo.
    jobs_enabled: bool = True

    # Legacy single-connection Immich setup (from before per-user connections). Users now connect their
    # own Immich in the app; if these are set they belong to the first admin.
    immich_base_url: str = ""
    immich_api_key: str = ""
    # Comma-separated: the poller watches every album named here. One is
    # enough for the share-sheet flow; a second lets a phone-album sync land
    # its photos somewhere distinct without changing any code.
    immich_album_name: str = "TBR Inbox"
    immich_poll_interval: int = 60
    anthropic_api_key: str = ""
    anthropic_model: str = ""
    google_books_api_key: str = ""

    # --- Digital library (services/library) ---
    # Where e-books and audiobooks are kept: `ebooks` and `audiobooks` inside
    # it are the folders Kavita and Audiobookshelf read. Empty turns it off.
    library_dir: str = ""
    # Downloads stop rather than leave less than this free on that disk.
    library_min_free_gb: float = 10
    # 128 sounds better, 64 is half the size. LibriVox offers both.
    library_audio_kbps: int = 128
    # Gutenberg's website refuses robots; its rsync mirrors are meant for this.
    gutenberg_mirror: str = "rsync://gutenberg.pglaf.org/gutenberg-epub"
    # The address this server uses, and the one a phone or browser opens
    # (the same if empty). Each person adds their own key under Account.
    kavita_url: str = ""
    kavita_public_url: str = ""
    audiobookshelf_url: str = ""
    audiobookshelf_public_url: str = ""
    # Where an old e-reader opens this app: plain http, on the home network,
    # e.g. http://192.168.1.10:8090/tbr. Empty: the address the app is open at.
    ereader_url: str = ""

    # --- Versions and updates (app/updates.py) ---
    app_version: str = "dev"  # set when the image is built
    tbr_updater_url: str = ""
    tbr_updater_token: str = ""
    # How this install is updated by hand; {version} is filled in.
    tbr_update_command: str = ""

    @property
    def immich_album_names(self) -> list[str]:
        return [n.strip() for n in self.immich_album_name.split(",") if n.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
