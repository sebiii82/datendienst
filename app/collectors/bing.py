"""Bing Webmaster Tools: Summen je Tag, Suchanfragen und Seiten (Wochenblöcke), eingehende Links."""
from __future__ import annotations

import datetime as dt
import logging
import re

import requests

from .. import db

log = logging.getLogger(__name__)

BASE = "https://ssl.bing.com/webmaster/api.svc/json/"
_DATE = re.compile(r"/Date\((-?\d+)([+-]\d{4})?\)/")


def parse_date(value: str) -> dt.date:
    """'/Date(1399100400000-0700)/' -> date (in der Zeitzone, die Bing mitliefert)."""
    m = _DATE.search(value or "")
    if not m:
        raise ValueError(f"Unbekanntes Bing-Datum: {value!r}")
    ms = int(m.group(1))
    offset = m.group(2)
    tz = dt.timezone.utc
    if offset:
        sign = 1 if offset[0] == "+" else -1
        tz = dt.timezone(sign * dt.timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5])))
    return dt.datetime.fromtimestamp(ms / 1000, tz=tz).date()


class BingClient:
    def __init__(self, api_key: str, session: requests.Session | None = None):
        self.api_key = api_key
        self.session = session or requests.Session()

    def call(self, method: str, **params):
        params["apikey"] = self.api_key
        resp = self.session.get(BASE + method, params=params, timeout=60)
        if resp.status_code != 200:
            raise RuntimeError(f"Bing {method}: HTTP {resp.status_code} {resp.text[:300]}")
        data = resp.json()
        return data.get("d", data)


def traffic_rows(site: str, items) -> list[tuple]:
    return [(site, parse_date(i["Date"]), int(i.get("Clicks", 0)), int(i.get("Impressions", 0))) for i in items]


def stats_rows(site: str, items) -> list[tuple]:
    # Bing liefert pro (Datum, Begriff) eine Zeile; doppelte Schlüssel zusammenfassen
    merged: dict[tuple, list] = {}
    for i in items:
        key = (site, parse_date(i["Date"]), i["Query"])
        row = merged.setdefault(key, [0, 0, i.get("AvgClickPosition"), i.get("AvgImpressionPosition")])
        row[0] += int(i.get("Clicks", 0))
        row[1] += int(i.get("Impressions", 0))
    return [(*k, *v) for k, v in merged.items()]


def sync_site(conn, client: BingClient, site: str, today: dt.date) -> int:
    total = 0
    with db.sync_run(conn, "bing", site) as info:
        total += db.upsert(conn, "bing_site_daily", ["site", "date", "clicks", "impressions"], ["site", "date"],
                           traffic_rows(site, client.call("GetRankAndTrafficStats", siteUrl=site)))
        total += db.upsert(conn, "bing_query_weekly",
                           ["site", "date", "query", "clicks", "impressions",
                            "avg_click_position", "avg_impression_position"],
                           ["site", "date", "query"],
                           stats_rows(site, client.call("GetQueryStats", siteUrl=site)))
        total += db.upsert(conn, "bing_page_weekly",
                           ["site", "date", "page", "clicks", "impressions",
                            "avg_click_position", "avg_impression_position"],
                           ["site", "date", "page"],
                           stats_rows(site, client.call("GetPageStats", siteUrl=site)))
        total += sync_links(conn, client, site, today)
        info["rows"] = total
    log.info("Bing %s: %s Zeilen", site, total)
    return total


def sync_links(conn, client: BingClient, site: str, today: dt.date, max_pages: int = 20) -> int:
    rows = []
    page = 0
    while page < max_pages:
        data = client.call("GetLinkCounts", siteUrl=site, page=page)
        for link in data.get("Links", []) or []:
            rows.append((site, link["Url"], int(link.get("Count", 0)), today))
        page += 1
        if page >= int(data.get("TotalPages", 0) or 0):
            break
    return db.upsert(conn, "bing_links", ["site", "page", "link_count", "fetched_on"],
                     ["site", "page", "fetched_on"], rows)


def sync(conn, cfg, today: dt.date, backfill: bool = False) -> None:
    if not cfg.bing_sites:
        return
    if not cfg.bing_api_key:
        log.warning("BING_API_KEY fehlt – Bing-Abruf übersprungen")
        return
    client = BingClient(cfg.bing_api_key)
    for site in cfg.bing_sites:
        try:
            sync_site(conn, client, site, today)
        except Exception:  # noqa: BLE001
            log.exception("Bing-Abruf für %s fehlgeschlagen", site)
