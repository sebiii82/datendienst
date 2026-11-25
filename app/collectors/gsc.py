"""Google Search Console: Summen je Tag und Detail je Suchanfrage/Seite/Gerät/Land."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Iterator

from .. import db

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]
ROW_LIMIT = 25000
CHUNK_DAYS = 7          # Detaildaten in Wochenstücken holen
BACKFILL_DAYS = 486     # so weit reicht die Search Console zurück (16 Monate)


def build_service(credentials_file: str):
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    creds = service_account.Credentials.from_service_account_file(credentials_file, scopes=SCOPES)
    return build("searchconsole", "v1", credentials=creds, cache_discovery=False)


def query_all(service, site: str, start: dt.date, end: dt.date, dimensions: list[str]) -> Iterator[dict]:
    """Holt alle Zeilen eines Zeitraums, seitenweise."""
    start_row = 0
    while True:
        body = {
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "dimensions": dimensions,
            "type": "web",
            "dataState": "all",
            "rowLimit": ROW_LIMIT,
            "startRow": start_row,
        }
        resp = service.searchanalytics().query(siteUrl=site, body=body).execute()
        rows = resp.get("rows", [])
        yield from rows
        if len(rows) < ROW_LIMIT:
            return
        start_row += ROW_LIMIT


def site_rows(site: str, api_rows) -> Iterator[tuple]:
    for r in api_rows:
        yield (site, r["keys"][0], int(r["clicks"]), int(r["impressions"]), r.get("position"))


def detail_rows(site: str, api_rows) -> Iterator[tuple]:
    for r in api_rows:
        date, query, page, device, country = r["keys"]
        yield (site, date, query, page, device, country,
               int(r["clicks"]), int(r["impressions"]), r.get("position"))


def _chunks(start: dt.date, end: dt.date, days: int) -> Iterator[tuple[dt.date, dt.date]]:
    cur = start
    while cur <= end:
        stop = min(end, cur + dt.timedelta(days=days - 1))
        yield cur, stop
        cur = stop + dt.timedelta(days=1)


def sync_site(conn, service, site: str, start: dt.date, end: dt.date) -> int:
    total = 0
    with db.sync_run(conn, "gsc", site, start, end) as info:
        n = db.replace_range(
            conn, "gsc_site_daily", "site", site, start, end,
            ["site", "date", "clicks", "impressions", "position"],
            site_rows(site, query_all(service, site, start, end, ["date"])))
        total += n
        for a, b in _chunks(start, end, CHUNK_DAYS):
            total += db.replace_range(
                conn, "gsc_detail_daily", "site", site, a, b,
                ["site", "date", "query", "page", "device", "country", "clicks", "impressions", "position"],
                detail_rows(site, query_all(service, site, a, b, ["date", "query", "page", "device", "country"])))
            conn.commit()
        info["rows"] = total
    log.info("GSC %s %s–%s: %s Zeilen", site, start, end, total)
    return total


def sync(conn, cfg, today: dt.date, backfill: bool = False) -> None:
    if not cfg.gsc_sites:
        return
    if not cfg.has_google:
        log.warning("Google-Schlüssel fehlt (GOOGLE_SERVICE_ACCOUNT) – Abruf übersprungen")
        return
    service = build_service(cfg.google_credentials)
    end = today - dt.timedelta(days=1)
    for site in cfg.gsc_sites:
        last = db.max_date(conn, "gsc_site_daily", "site", site)
        if backfill or last is None:
            start = today - dt.timedelta(days=BACKFILL_DAYS)
        else:
            start = min(last, end) - dt.timedelta(days=cfg.gsc_refresh_days)
        try:
            sync_site(conn, service, site, start, end)
        except Exception:  # noqa: BLE001 – nächste Property trotzdem holen
            log.exception("GSC-Abruf für %s fehlgeschlagen", site)
