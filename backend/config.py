"""Settings — the only module that reads the environment.

Hrin Sahayta runs on Google Cloud alone. Every real capability is a Google
service reached through Application Default Credentials (the Cloud Run
service account in production, `gcloud auth application-default login` on a
laptop), so there are no API keys in this file or in the environment.

With no Google project configured the app still starts: document parsing
falls back to the seeded fixtures, cases live in memory, and the Workspace
actions (Docs, Calendar, Gmail) are recorded but not performed. Each of
those states is reported at /health so a fallback is never silent.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
FIXTURES_DIR = PROJECT_ROOT / "fixtures"
CORPUS_DIR = BACKEND_DIR / "corpus"
FRONTEND_DIR = PROJECT_ROOT / "frontend"

VERSION = "0.1.0"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    host: str = "0.0.0.0"
    port: int = 8080
    log_level: str = "info"

    # --- Google Cloud --------------------------------------------------------
    google_cloud_project: str | None = None
    #: Where the Live model runs. asia-south1 is Mumbai: audio stays in India.
    live_location: str = "asia-south1"
    live_model: str = "gemini-3.8-live"
    #: A warm male voice to match Madhav Kaka on screen. Blank = the model's default voice.
    live_voice: str | None = "Achird"
    live_affective_dialog: bool = True
    live_proactive_audio: bool = True
    #: Where the Flash model runs (document vision, prose pass).
    flash_location: str = "global"
    flash_model: str = "gemini-3.8-flash"
    provider_timeout_seconds: float = Field(default=55.0, gt=0)

    # --- Firestore -----------------------------------------------------------
    #: "firestore" uses Cloud Firestore; "memory" keeps cases in this process.
    case_store: str = "auto"
    firestore_database: str = "(default)"
    case_ttl_days: int = 30

    # --- Workspace actions (Apps Script web app, runs as the account owner) --
    apps_script_url: str | None = None
    apps_script_secret: str | None = None
    #: Demo safety: the "lender" address letters are sent to. Never a real lender.
    lender_demo_email: str | None = None
    counsellor_email: str | None = None

    # --- Counsellor console --------------------------------------------------
    counsellor_passcode: str | None = None

    # --- Case Assist in Gemini Enterprise -----------------------------------
    #: Google account emails (comma or semicolon separated) allowed to approve and act on cases.
    counsellor_emails: str | None = None
    #: OAuth client ID registered as the Gemini Enterprise authorization for Case Assist;
    #: user tokens issued to any other client are rejected.
    ge_oauth_client_id: str | None = None
    #: The borrower app's public URL, for links Case Assist hands counsellors.
    public_app_url: str | None = None

    # --- Sensitive Data Protection, BigQuery, Vertex AI Search, TTS ----------
    use_dlp: bool = True
    dlp_location: str = "global"
    #: BigQuery dataset for the NBFC register and anonymised insights. Unset = off.
    bq_dataset: str | None = None
    bq_location: str = "asia-south1"
    #: Vertex AI Search data store holding the legal corpus. Unset = local BM25 only.
    vertex_search_datastore: str | None = None

    # --- Retrieval (unchanged from Hrin Vidhi) -------------------------------
    rag_min_score: float = 0.18
    rag_min_coverage: float = 0.34
    rag_relative_floor: float = 0.55
    rag_relative_coverage: float = 0.6
    rag_top_k: int = 4
    embedding_model: str = "all-MiniLM-L6-v2"

    @model_validator(mode="before")
    @classmethod
    def _blank_means_unset(cls, values):
        if isinstance(values, dict):
            # A blank variable is an unset one: fall back to the default.
            return {k: v for k, v in values.items() if not (isinstance(v, str) and not v.strip())}
        return values

    @property
    def counsellor_roster(self) -> set[str]:
        raw = ",".join(x for x in (self.counsellor_emails, self.counsellor_email) if x)
        return {e.strip().lower() for e in raw.replace(";", ",").split(",") if e.strip()}

    @property
    def has_google(self) -> bool:
        return bool(self.google_cloud_project)

    @property
    def has_workspace(self) -> bool:
        return bool(self.apps_script_url and self.apps_script_secret)

    @property
    def use_bigquery(self) -> bool:
        return self.has_google and bool(self.bq_dataset)

    @property
    def use_vertex_search(self) -> bool:
        return self.has_google and bool(self.vertex_search_datastore)

    @property
    def use_firestore(self) -> bool:
        if self.case_store == "memory":
            return False
        if self.case_store == "firestore":
            return True
        return self.has_google


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
