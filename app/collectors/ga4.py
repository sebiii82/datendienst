"""Google Analytics 4: Sitzungen je Landingpage/Kanal und Schlüsselereignisse."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Iterator

from .. import db

log = logging.getLogger(__name__)

PAGE_SIZE = 100000


def build_client(credentials_file: str):
    from google.analytics.data_v1beta import BetaAnalyticsDataClient
    return BetaAnalyticsDataClient.from_service_account_file(credentials_file)


def run_report(client, property_id: str, start: dt.date, end: dt.date,
               dimensions: list[str], metrics: list[str], dimension_filter=None) -> Iterator[tuple[list, list]]:
    from google.analytics.data_v1beta.types import DateRange, Dimension, Metric, RunReportRequest
    offset = 0
    while True:
        req = RunReportRequest(
            property=f"properties/{property_id}",
            date_ranges=[DateRange(start_date=start.isoformat(), end_date=end.isoformat())],
            dimensions=[Dimension(name=d) for d in dimensions],
            metrics=[Metric(name=m) for m in metrics],
            limit=PAGE_SIZE,
            offset=offset,
        )
        if dimension_filter is not None:
            req.dimension_filter = dimension_filter
        resp = client.run_report(req)
        for row in resp.rows:
            yield [v.value for v in row.dimension_values], [v.value for v in row.metric_values]
        offset += len(resp.rows)
        if not resp.rows or offset >= resp.row_count:
            return


def _date(v: str) -> dt.date:
    return dt.datetime.strptime(v, "%Y%m%d").date()


def landing_rows(prop: str, rows) -> Iterator[tuple]:
    for dims, mets in rows:
        date, landing, channel, source, medium = dims
        sessions, engaged, key_events, revenue = mets
        yield (prop, _date(date), landing or "(nicht gesetzt)", channel, source, medium,
               int(float(sessions)), int(float(engaged)), float(key_events), float(revenue))


def key_event_rows(prop: str, rows) -> Iterator[tuple]:
    for dims, mets in rows:
        date, event, landing, channel = dims
        yield (prop, _date(date), event, landing or "(nicht gesetzt)", channel, int(float(mets[0])))


def key_event_filter():
    from google.analytics.data_v1beta.types import Filter, FilterExpression
    return FilterExpression(filter=Filter(field_name="isKeyEvent",
                                          string_filter=Filter.StringFilter(value="true")))


def sync_property(conn, client, property_id: str, label: str, start: dt.date, end: dt.date) -> int:
    total = 0
    with db.sync_run(conn, "ga4", label, start, end) as info:
        total += db.replace_range(
            conn, "ga4_landing_daily", "property", label, start, end,
            ["property", "date", "landing_page", "channel", "source", "medium",
             "sessions", "engaged_sessions", "key_events", "revenue"],
            landing_rows(label, run_report(
                client, property_id, start, end,
                ["date", "landingPage", "sessionDefaultChannelGroup", "sessionSource", "sessionMedium"],
                ["sessions", "engagedSessions", "keyEvents", "totalRevenue"])))
        total += db.replace_range(
            conn, "ga4_key_events_daily", "property", label, start, end,
            ["property", "date", "event_name", "landing_page", "channel", "events"],
            key_event_rows(label, run_report(
                client, property_id, start, end,
                ["date", "eventName", "landingPage", "sessionDefaultChannelGroup"],
                ["eventCount"], key_event_filter())))
        info["rows"] = total
    log.info("GA4 %s %s–%s: %s Zeilen", label, start, end, total)
    return total


def sync(conn, cfg, today: dt.date, backfill: bool = False) -> None:
    if not cfg.ga4_properties:
        return
    if not cfg.has_google:
        log.warning("Google-Schlüssel fehlt (GOOGLE_SERVICE_ACCOUNT) – Abruf übersprungen")
        return
    client = build_client(cfg.google_credentials)
    end = today - dt.timedelta(days=1)
    for property_id, label in cfg.ga4_properties.items():
        last = db.max_date(conn, "ga4_landing_daily", "property", label)
        if backfill or last is None:
            start = today - dt.timedelta(days=cfg.ga4_backfill_days)
        else:
            start = min(last, end) - dt.timedelta(days=cfg.ga4_refresh_days)
        try:
            sync_property(conn, client, property_id, label, start, end)
        except Exception:  # noqa: BLE001
            log.exception("GA4-Abruf für %s fehlgeschlagen", label)
