"""Abfragen für den MCP-Server. Nur Lesen; alle Spalten und Sortierungen kommen aus festen Listen."""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

import psycopg

MAX_LIMIT = 5000

PERIODS = {
    "date": "date",
    "week": "to_char(date, 'IYYY-\"W\"IW')",
    "month": "to_char(date, 'YYYY-MM')",
}

_PRESET = re.compile(r"^last_(\d+)(d|w|m)$")


class QueryError(ValueError):
    pass


def resolve_range(conn, table: str, key_col: str, keys: list[str] | None,
                  preset: str | None, date_from: str | None, date_to: str | None) -> tuple[dt.date, dt.date]:
    """Zeitraum bestimmen. Ohne date_to endet er am letzten Tag mit Daten."""
    if date_to:
        end = dt.date.fromisoformat(date_to)
    else:
        sql = f"SELECT max(date) FROM {table}"
        params: list = []
        if keys:
            sql += f" WHERE {key_col} = ANY(%s)"
            params.append(keys)
        end = conn.execute(sql, params).fetchone()[0] or dt.date.today()
    if date_from:
        return dt.date.fromisoformat(date_from), end
    m = _PRESET.match(preset or "last_28d")
    if not m:
        raise QueryError("preset muss wie last_28d, last_12w oder last_16m aussehen")
    n, unit = int(m.group(1)), m.group(2)
    days = n if unit == "d" else n * 7 if unit == "w" else round(n * 30.44)
    return end - dt.timedelta(days=days - 1), end


def _clean(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 4)
    return value


def run(conn, sql: str, params: list, limit: int) -> dict:
    cur = conn.execute(sql, params + [limit + 1])
    columns = [c.name for c in cur.description]
    rows = [dict(zip(columns, (_clean(v) for v in r))) for r in cur.fetchall()]
    truncated = len(rows) > limit
    return {"columns": columns, "rows": rows[:limit], "truncated": truncated}


def _limit(limit: int | None) -> int:
    return max(1, min(int(limit or 500), MAX_LIMIT))


def _group_sql(group_by: list[str], allowed: dict[str, str]) -> tuple[list[str], list[str]]:
    selects, groups = [], []
    for g in group_by:
        if g not in allowed:
            raise QueryError(f"group_by '{g}' ist nicht erlaubt. Erlaubt: {', '.join(allowed)}")
        selects.append(f"{allowed[g]} AS {g}")
        groups.append(allowed[g])
    return selects, groups


def _order(order_by: str | None, allowed: set[str], group_by: list[str], default: str) -> str:
    raw = order_by or default
    col = raw.lstrip("-")
    if col not in allowed and col not in group_by:
        raise QueryError(f"order_by '{col}' ist nicht erlaubt. Erlaubt: {', '.join(sorted(allowed | set(group_by)))}")
    # Zeitachsen aufsteigend, alles andere absteigend; ein '-' davor kehrt die Richtung um
    ascending = col in PERIODS
    if raw.startswith("-"):
        ascending = not ascending
    return f"{col} {'ASC' if ascending else 'DESC'} NULLS LAST"


# --------------------------------------------------------------------------- Google Search Console

GSC_SITE_DIMS = {**PERIODS, "site": "site"}
GSC_DETAIL_DIMS = {**PERIODS, "site": "site", "query": "query", "page": "page",
                   "device": "device", "country": "country"}
GSC_METRICS = """
    sum(clicks)::bigint AS clicks,
    sum(impressions)::bigint AS impressions,
    round((sum(clicks)::numeric / nullif(sum(impressions), 0)) * 100, 2) AS ctr_pct,
    round((sum(position * impressions) / nullif(sum(impressions), 0))::numeric, 1) AS position
"""


def gsc_performance(conn, sites=None, preset=None, date_from=None, date_to=None, group_by=None,
                    query_contains=None, queries=None, page_contains=None, device=None, country=None,
                    min_impressions=None, order_by=None, limit=None) -> dict:
    group_by = group_by or ["date"]
    queries = [q.strip().lower() for q in (queries or []) if q and q.strip()]
    needs_detail = (set(group_by) - set(GSC_SITE_DIMS)) or query_contains or queries or page_contains or device or country
    table = "gsc_detail_daily" if needs_detail else "gsc_site_daily"
    start, end = resolve_range(conn, "gsc_site_daily", "site", sites, preset, date_from, date_to)
    selects, groups = _group_sql(group_by, GSC_DETAIL_DIMS if needs_detail else GSC_SITE_DIMS)
    where, params = ["date BETWEEN %s AND %s"], [start, end]
    if sites:
        where.append("site = ANY(%s)"); params.append(sites)
    if query_contains:
        where.append("query ILIKE %s"); params.append(f"%{query_contains}%")
    if queries:
        where.append("lower(query) = ANY(%s)"); params.append(queries)
    if page_contains:
        where.append("page ILIKE %s"); params.append(f"%{page_contains}%")
    if device:
        where.append("device = %s"); params.append(device.upper())
    if country:
        where.append("country = %s"); params.append(country.lower())
    having, hparams = "", []
    if min_impressions:
        having = "HAVING sum(impressions) >= %s"; hparams.append(int(min_impressions))
    order = _order(order_by, {"clicks", "impressions", "ctr_pct", "position"}, group_by,
                   group_by[0] if group_by[0] in PERIODS else "clicks")
    sql = (f"SELECT {', '.join(selects)}, {GSC_METRICS} FROM {table} WHERE {' AND '.join(where)} "
           f"GROUP BY {', '.join(groups)} {having} ORDER BY {order} LIMIT %s")
    out = run(conn, sql, params + hparams, _limit(limit))
    out["period"] = {"from": start.isoformat(), "to": end.isoformat()}
    out["table"] = table
    if needs_detail:
        out["note"] = ("Detaildaten ohne anonymisierte Suchanfragen: Summen liegen unter den "
                       "Gesamtwerten der Search Console.")
    return out


def gsc_change(conn, dimension="query", sites=None, days=28, date_to=None,
               min_impressions=20, order_by="clicks_change", limit=None) -> dict:
    """Vergleicht die letzten `days` Tage mit den `days` Tagen davor."""
    allowed = {"site": "site", "query": "query", "page": "page", "device": "device", "country": "country"}
    if dimension not in allowed:
        raise QueryError(f"dimension muss eine von {', '.join(allowed)} sein")
    table = "gsc_site_daily" if dimension == "site" else "gsc_detail_daily"
    _, end = resolve_range(conn, "gsc_site_daily", "site", sites, None, None, date_to)
    cur_start = end - dt.timedelta(days=days - 1)
    prev_end = cur_start - dt.timedelta(days=1)
    prev_start = prev_end - dt.timedelta(days=days - 1)
    where, params = ["date BETWEEN %s AND %s"], [prev_start, end]
    if sites:
        where.append("site = ANY(%s)"); params.append(sites)
    order_cols = {"clicks_change", "impressions_change", "position_change", "clicks", "impressions",
                  "clicks_prev", "impressions_prev"}
    col = (order_by or "clicks_change").lstrip("-")
    if col not in order_cols:
        raise QueryError(f"order_by muss eine von {', '.join(sorted(order_cols))} sein")
    direction = "ASC" if (order_by or "").startswith("-") else "DESC"
    dim = allowed[dimension]
    sql = f"""
        WITH agg AS (
            SELECT {dim} AS {dimension},
                sum(clicks) FILTER (WHERE date >= %s) AS clicks,
                sum(impressions) FILTER (WHERE date >= %s) AS impressions,
                sum(position * impressions) FILTER (WHERE date >= %s) AS pos_w,
                sum(clicks) FILTER (WHERE date <= %s) AS clicks_prev,
                sum(impressions) FILTER (WHERE date <= %s) AS impressions_prev,
                sum(position * impressions) FILTER (WHERE date <= %s) AS pos_w_prev
            FROM {table} WHERE {' AND '.join(where)} GROUP BY {dim}
        )
        SELECT {dimension},
            coalesce(clicks, 0)::bigint AS clicks, coalesce(clicks_prev, 0)::bigint AS clicks_prev,
            (coalesce(clicks, 0) - coalesce(clicks_prev, 0))::bigint AS clicks_change,
            coalesce(impressions, 0)::bigint AS impressions, coalesce(impressions_prev, 0)::bigint AS impressions_prev,
            (coalesce(impressions, 0) - coalesce(impressions_prev, 0))::bigint AS impressions_change,
            round((pos_w / nullif(impressions, 0))::numeric, 1) AS position,
            round((pos_w_prev / nullif(impressions_prev, 0))::numeric, 1) AS position_prev,
            round((pos_w / nullif(impressions, 0) - pos_w_prev / nullif(impressions_prev, 0))::numeric, 1)
                AS position_change
        FROM agg
        WHERE greatest(coalesce(impressions, 0), coalesce(impressions_prev, 0)) >= %s
        ORDER BY {col} {direction} NULLS LAST LIMIT %s
    """
    p = [cur_start] * 3 + [prev_end] * 3 + params + [int(min_impressions or 0)]
    out = run(conn, sql, p, _limit(limit))
    out["period"] = {"from": cur_start.isoformat(), "to": end.isoformat()}
    out["previous_period"] = {"from": prev_start.isoformat(), "to": prev_end.isoformat()}
    return out


# --------------------------------------------------------------------------- Bing

BING_DAILY_DIMS = {**PERIODS, "site": "site"}
BING_QUERY_DIMS = {**PERIODS, "site": "site", "query": "query"}
BING_PAGE_DIMS = {**PERIODS, "site": "site", "page": "page"}


def bing_performance(conn, sites=None, preset=None, date_from=None, date_to=None, group_by=None,
                     text_contains=None, min_impressions=None, order_by=None, limit=None) -> dict:
    group_by = group_by or ["date"]
    if "query" in group_by and "page" in group_by:
        raise QueryError("Bing liefert Suchanfragen und Seiten getrennt: nur 'query' oder 'page' verwenden")
    if "query" in group_by:
        table, dims, text_col = "bing_query_weekly", BING_QUERY_DIMS, "query"
    elif "page" in group_by:
        table, dims, text_col = "bing_page_weekly", BING_PAGE_DIMS, "page"
    else:
        table, dims, text_col = "bing_site_daily", BING_DAILY_DIMS, None
    start, end = resolve_range(conn, table, "site", sites, preset, date_from, date_to)
    selects, groups = _group_sql(group_by, dims)
    where, params = ["date BETWEEN %s AND %s"], [start, end]
    if sites:
        where.append("site = ANY(%s)"); params.append(sites)
    if text_contains:
        if not text_col:
            raise QueryError("text_contains braucht group_by 'query' oder 'page'")
        where.append(f"{text_col} ILIKE %s"); params.append(f"%{text_contains}%")
    metrics = ("sum(clicks)::bigint AS clicks, sum(impressions)::bigint AS impressions, "
               "round((sum(clicks)::numeric / nullif(sum(impressions), 0)) * 100, 2) AS ctr_pct")
    allowed_order = {"clicks", "impressions", "ctr_pct"}
    if text_col:
        metrics += (", round((sum(avg_impression_position * impressions) / nullif(sum(impressions), 0))"
                    "::numeric, 1) AS avg_impression_position")
        allowed_order.add("avg_impression_position")
    having, hparams = "", []
    if min_impressions:
        having = "HAVING sum(impressions) >= %s"; hparams.append(int(min_impressions))
    order = _order(order_by, allowed_order, group_by, group_by[0] if group_by[0] in PERIODS else "clicks")
    sql = (f"SELECT {', '.join(selects)}, {metrics} FROM {table} WHERE {' AND '.join(where)} "
           f"GROUP BY {', '.join(groups)} {having} ORDER BY {order} LIMIT %s")
    out = run(conn, sql, params + hparams, _limit(limit))
    out["period"] = {"from": start.isoformat(), "to": end.isoformat()}
    if text_col:
        out["note"] = "Bing liefert Suchanfragen und Seiten in Wochenblöcken (Datum = Wochenstichtag)."
    return out


def bing_links(conn, sites=None, page_contains=None, limit=None) -> dict:
    where, params = ["fetched_on = (SELECT max(fetched_on) FROM bing_links b2 WHERE b2.site = bing_links.site)"], []
    if sites:
        where.append("site = ANY(%s)"); params.append(sites)
    if page_contains:
        where.append("page ILIKE %s"); params.append(f"%{page_contains}%")
    sql = (f"SELECT site, page, link_count, fetched_on FROM bing_links WHERE {' AND '.join(where)} "
           f"ORDER BY link_count DESC LIMIT %s")
    return run(conn, sql, params, _limit(limit))


# --------------------------------------------------------------------------- Google Analytics 4

GA4_DIMS = {**PERIODS, "property": "property", "landing_page": "landing_page", "channel": "channel",
            "source": "source", "medium": "medium"}


def ga4_landing(conn, properties=None, preset=None, date_from=None, date_to=None, group_by=None,
                landing_contains=None, channel=None, order_by=None, limit=None) -> dict:
    group_by = group_by or ["date"]
    start, end = resolve_range(conn, "ga4_landing_daily", "property", properties, preset, date_from, date_to)
    selects, groups = _group_sql(group_by, GA4_DIMS)
    where, params = ["date BETWEEN %s AND %s"], [start, end]
    if properties:
        where.append("property = ANY(%s)"); params.append(properties)
    if landing_contains:
        where.append("landing_page ILIKE %s"); params.append(f"%{landing_contains}%")
    if channel:
        where.append("channel = %s"); params.append(channel)
    metrics = ("sum(sessions)::bigint AS sessions, sum(engaged_sessions)::bigint AS engaged_sessions, "
               "round(sum(key_events)::numeric, 1) AS key_events, round(sum(revenue)::numeric, 2) AS revenue, "
               "round((sum(key_events)::numeric / nullif(sum(sessions), 0)) * 100, 2) AS key_event_rate_pct")
    order = _order(order_by, {"sessions", "engaged_sessions", "key_events", "revenue", "key_event_rate_pct"},
                   group_by, group_by[0] if group_by[0] in PERIODS else "sessions")
    sql = (f"SELECT {', '.join(selects)}, {metrics} FROM ga4_landing_daily WHERE {' AND '.join(where)} "
           f"GROUP BY {', '.join(groups)} ORDER BY {order} LIMIT %s")
    out = run(conn, sql, params, _limit(limit))
    out["period"] = {"from": start.isoformat(), "to": end.isoformat()}
    return out


GA4_EVENT_DIMS = {**PERIODS, "property": "property", "event_name": "event_name",
                  "landing_page": "landing_page", "channel": "channel"}


def ga4_key_events(conn, properties=None, preset=None, date_from=None, date_to=None, group_by=None,
                   event_name=None, landing_contains=None, channel=None, limit=None) -> dict:
    group_by = group_by or ["event_name"]
    start, end = resolve_range(conn, "ga4_key_events_daily", "property", properties, preset, date_from, date_to)
    selects, groups = _group_sql(group_by, GA4_EVENT_DIMS)
    where, params = ["date BETWEEN %s AND %s"], [start, end]
    if properties:
        where.append("property = ANY(%s)"); params.append(properties)
    if event_name:
        where.append("event_name = %s"); params.append(event_name)
    if landing_contains:
        where.append("landing_page ILIKE %s"); params.append(f"%{landing_contains}%")
    if channel:
        where.append("channel = %s"); params.append(channel)
    order = _order(None, {"events"}, group_by, group_by[0] if group_by[0] in PERIODS else "events")
    sql = (f"SELECT {', '.join(selects)}, sum(events)::bigint AS events FROM ga4_key_events_daily "
           f"WHERE {' AND '.join(where)} GROUP BY {', '.join(groups)} ORDER BY {order} LIMIT %s")
    out = run(conn, sql, params, _limit(limit))
    out["period"] = {"from": start.isoformat(), "to": end.isoformat()}
    return out


# --------------------------------------------------------------------------- Überblick

def sources_overview(conn) -> dict:
    sql = """
        SELECT 'gsc' AS source, site AS target, min(date) AS first_date, max(date) AS last_date,
               sum(clicks)::bigint AS clicks FROM gsc_site_daily GROUP BY site
        UNION ALL
        SELECT 'bing', site, min(date), max(date), sum(clicks)::bigint FROM bing_site_daily GROUP BY site
        UNION ALL
        SELECT 'ga4', property, min(date), max(date), sum(sessions)::bigint FROM ga4_landing_daily GROUP BY property
        ORDER BY 1, 2 LIMIT %s
    """
    data = run(conn, sql, [], 1000)
    log = conn.execute("""
        SELECT DISTINCT ON (source, target) source, target, status, rows, message, started_at, finished_at
        FROM sync_log ORDER BY source, target, started_at DESC
    """)
    cols = [c.name for c in log.description]
    data["last_sync"] = [dict(zip(cols, (_clean(v) for v in r))) for r in log.fetchall()]
    return data


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=True)
