"""Konfiguration aus Umgebungsvariablen.

Geheimnisse kommen nie aus dem Code:
- Datenbank-Passwort und MCP-Token erzeugt der init-Container beim ersten Start in /secrets.
- Google-Dienstkonto-Schlüssel und Bing-Key werden über die Einrichtungsseite (/setup/<token>) in
  /keys gespeichert. Alternativ: GOOGLE_SERVICE_ACCOUNT (JSON oder Base64) bzw. BING_API_KEY.
"""
import base64
import os
from dataclasses import dataclass, field
from pathlib import Path


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _pairs(name: str) -> dict[str, str]:
    """'123=stick.at,456=scholaris.at' -> {'123': 'stick.at', '456': 'scholaris.at'}"""
    out: dict[str, str] = {}
    for item in _list(name):
        key, _, label = item.partition("=")
        out[key.strip()] = (label or key).strip()
    return out


def _read_file(env_name: str) -> str:
    path = os.getenv(env_name)
    return Path(path).read_text().strip() if path and Path(path).exists() else ""


def _database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    password = _read_file("POSTGRES_PASSWORD_FILE") or os.getenv("POSTGRES_PASSWORD", "")
    host = os.getenv("POSTGRES_HOST", "db")
    return f"postgresql://datendienst:{password}@{host}:5432/datendienst"


def _google_credentials() -> str:
    """Pfad zur Schlüsseldatei. Aus GOOGLE_SERVICE_ACCOUNT wird eine Datei mit Rechten 600 geschrieben."""
    raw = os.getenv("GOOGLE_SERVICE_ACCOUNT", "").strip()
    if raw:
        text = raw if raw.startswith("{") else base64.b64decode(raw).decode()
        target = Path(os.getenv("GOOGLE_CREDENTIALS_RUNTIME", "/tmp/google-service-account.json"))
        target.touch(mode=0o600, exist_ok=True)
        target.write_text(text)
        return str(target)
    keys_file = Path(os.getenv("KEYS_DIR", "/keys")) / "google-service-account.json"
    if keys_file.exists():
        return str(keys_file)
    return os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/service-account.json")


def _bing_key() -> str:
    key = os.getenv("BING_API_KEY", "").strip()
    if key:
        return key
    f = Path(os.getenv("KEYS_DIR", "/keys")) / "bing_api_key"
    return f.read_text().strip() if f.exists() else ""


@dataclass(frozen=True)
class Config:
    database_url: str = field(default_factory=_database_url)
    timezone: str = field(default_factory=lambda: os.getenv("TZ", "Europe/Vienna"))
    google_credentials: str = field(default_factory=_google_credentials)

    gsc_sites: list[str] = field(default_factory=lambda: _list("GSC_SITES"))
    bing_sites: list[str] = field(default_factory=lambda: _list("BING_SITES"))
    bing_api_key: str = field(default_factory=_bing_key)
    ga4_properties: dict[str, str] = field(default_factory=lambda: _pairs("GA4_PROPERTIES"))

    sync_hour: int = field(default_factory=lambda: int(os.getenv("SYNC_HOUR", "6")))
    gsc_refresh_days: int = field(default_factory=lambda: int(os.getenv("GSC_REFRESH_DAYS", "5")))
    ga4_refresh_days: int = field(default_factory=lambda: int(os.getenv("GA4_REFRESH_DAYS", "3")))
    ga4_backfill_days: int = field(default_factory=lambda: int(os.getenv("GA4_BACKFILL_DAYS", "425")))

    mcp_token: str = field(default_factory=lambda: os.getenv("MCP_TOKEN") or _read_file("MCP_TOKEN_FILE"))
    mcp_public_host: str = field(default_factory=lambda: os.getenv("MCP_PUBLIC_HOST", "localhost"))

    @property
    def has_google(self) -> bool:
        return Path(self.google_credentials).exists()


def load() -> Config:
    return Config()
