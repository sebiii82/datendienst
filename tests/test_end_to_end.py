"""End-to-End-Test mit echter Postgres und nachgebauten API-Antworten.

    DATABASE_URL=postgresql://... python -m tests.test_end_to_end
"""
import asyncio
import datetime as dt
import json
import os
import random
import threading
import time
import types

os.environ.setdefault("MCP_TOKEN", "test-token-0123456789abcdefghij")
os.environ.setdefault("MCP_PUBLIC_HOST", "localhost")

from app import config, db, queries  # noqa: E402
from app.collectors import bing, ga4, gsc  # noqa: E402

URL = os.environ["DATABASE_URL"]
TODAY = dt.date(2026, 11, 24)
random.seed(1)


# ------------------------------------------------------------------ Fake GSC
class FakeGsc:
    def __init__(self):
        self.calls = 0

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.calls += 1
        start = dt.date.fromisoformat(body["startDate"]); end = dt.date.fromisoformat(body["endDate"])
        dims = body["dimensions"]
        rows = []
        d = start
        while d <= end:
            if dims == ["date"]:
                rows.append({"keys": [d.isoformat()], "clicks": 10, "impressions": 800, "position": 15.0})
            else:
                for q, p in [("stickerei wien", "/"), ("patches sticken lassen", "/patches"),
                             ("kappen besticken", "/kappen")]:
                    for dev in ("MOBILE", "DESKTOP"):
                        rows.append({"keys": [d.isoformat(), q, "https://www.stick.at" + p, dev, "aut"],
                                     "clicks": random.randint(0, 3), "impressions": random.randint(20, 80),
                                     "position": random.uniform(3, 20)})
            d += dt.timedelta(days=1)
        page = rows[body["startRow"]: body["startRow"] + body["rowLimit"]]
        return types.SimpleNamespace(execute=lambda: {"rows": page} if page else {})


# ------------------------------------------------------------------ Fake Bing
class FakeBing:
    def call(self, method, **params):
        if method == "GetRankAndTrafficStats":
            return [{"Date": f"/Date({int(dt.datetime(2026, 11, d, 8).timestamp()*1000)}-0800)/",
                     "Clicks": d, "Impressions": d * 20} for d in range(1, 21)]
        if method in ("GetQueryStats", "GetPageStats"):
            return [{"Date": "/Date(1763712000000)/", "Query": "stickerei wien" if method == "GetQueryStats" else "https://www.stick.at/",
                     "Clicks": 3, "Impressions": 40, "AvgClickPosition": 4, "AvgImpressionPosition": 6}] * 2
        if method == "GetLinkCounts":
            return {"Links": [{"Url": "https://www.stick.at/", "Count": 42}], "TotalPages": 1}
        raise AssertionError(method)


# ------------------------------------------------------------------ Fake GA4
def fake_run_report(client, property_id, start, end, dimensions, metrics, dimension_filter=None):
    d = start
    while d <= end:
        ds = d.strftime("%Y%m%d")
        if "eventName" in dimensions:
            yield [ds, "generate_lead", "/patches", "Organic Search"], ["2"]
        else:
            yield [ds, "/patches", "Organic Search", "google", "organic"], ["12", "8", "2", "0"]
            yield [ds, "", "Direct", "(direct)", "(none)"], ["5", "3", "0", "0"]
        d += dt.timedelta(days=1)


def main():
    db.apply_schema(URL)
    db.apply_schema(URL)  # zweimal: muss idempotent sein
    cfg = config.load()

    with db.connect(URL) as conn:
        # GSC: 20 Tage, zweimal (Aktualisierung darf nicht doppeln)
        fake = FakeGsc()
        gsc.sync_site(conn, fake, "sc-domain:stick.at", dt.date(2026, 11, 1), dt.date(2026, 11, 20))
        gsc.sync_site(conn, fake, "sc-domain:stick.at", dt.date(2026, 11, 15), dt.date(2026, 11, 20))
        n = conn.execute("select count(*) from gsc_site_daily").fetchone()[0]
        assert n == 20, n
        n = conn.execute("select count(*) from gsc_detail_daily").fetchone()[0]
        assert n == 20 * 6, n

        # Paging: mehr als ROW_LIMIT Zeilen
        old = gsc.ROW_LIMIT; gsc.ROW_LIMIT = 7
        rows = list(gsc.query_all(fake, "x", dt.date(2026, 11, 1), dt.date(2026, 11, 3), ["date", "q", "p", "d", "c"]))
        gsc.ROW_LIMIT = old
        assert len(rows) == 18, len(rows)

        # Bing zweimal (Upsert)
        bing.sync_site(conn, FakeBing(), "https://www.stick.at/", TODAY)
        bing.sync_site(conn, FakeBing(), "https://www.stick.at/", TODAY)
        assert conn.execute("select count(*) from bing_site_daily").fetchone()[0] == 20
        r = conn.execute("select clicks, impressions from bing_query_weekly").fetchall()
        assert r == [(6, 80)], r
        assert bing.parse_date("/Date(1399100400000-0700)/") == dt.date(2014, 5, 3)

        # GA4
        ga4.run_report = fake_run_report
        ga4.sync_property(conn, None, "259029535", "stick.at", dt.date(2026, 11, 1), dt.date(2026, 11, 20))
        assert conn.execute("select count(*) from ga4_landing_daily").fetchone()[0] == 40
        assert conn.execute("select count(*) from ga4_key_events_daily").fetchone()[0] == 20

        # Fehler werden protokolliert
        class Boom:
            def searchanalytics(self): raise RuntimeError("API kaputt")
        try:
            gsc.sync_site(conn, Boom(), "sc-domain:kaputt.at", dt.date(2026, 11, 1), dt.date(2026, 11, 2))
        except RuntimeError:
            pass
        st = conn.execute("select status, message from sync_log where target='sc-domain:kaputt.at'").fetchone()
        assert st == ("error", "API kaputt"), st

    # ---------------------------------------------------------------- Abfragen
    with queries.connect(URL) as conn:
        out = queries.gsc_performance(conn, preset="last_7d")
        assert out["period"] == {"from": "2026-11-14", "to": "2026-11-20"}, out["period"]
        assert len(out["rows"]) == 7 and out["rows"][0]["date"] == "2026-11-14", out["rows"][:2]
        assert out["rows"][0]["clicks"] == 10 and out["rows"][0]["ctr_pct"] == 1.25, out["rows"][0]

        out = queries.gsc_performance(conn, group_by=["query"], preset="last_28d", order_by="impressions")
        assert out["table"] == "gsc_detail_daily" and len(out["rows"]) == 3
        assert out["rows"][0]["impressions"] >= out["rows"][1]["impressions"]

        out = queries.gsc_performance(conn, group_by=["month", "device"], query_contains="patch")
        assert {r["device"] for r in out["rows"]} == {"MOBILE", "DESKTOP"}

        out = queries.gsc_performance(conn, group_by=["month", "query"], queries=["Kappen besticken", "stickerei wien"])
        assert {r["query"] for r in out["rows"]} == {"kappen besticken", "stickerei wien"}, out["rows"]

        out = queries.gsc_change(conn, dimension="query", days=7)
        assert out["previous_period"] == {"from": "2026-11-07", "to": "2026-11-13"}, out
        assert len(out["rows"]) == 3 and "clicks_change" in out["rows"][0]

        out = queries.bing_performance(conn, group_by=["week"])
        assert out["rows"], out
        out = queries.bing_performance(conn, group_by=["query"], preset="last_16m")
        assert out["rows"][0]["clicks"] == 6, out
        assert queries.bing_links(conn)["rows"][0]["link_count"] == 42

        out = queries.ga4_landing(conn, group_by=["landing_page", "channel"])
        assert out["rows"][0]["landing_page"] == "/patches" and out["rows"][0]["key_events"] == 40.0, out["rows"]
        out = queries.ga4_key_events(conn)
        assert out["rows"] == [{"event_name": "generate_lead", "events": 40}], out

        ov = queries.sources_overview(conn)
        assert len(ov["rows"]) == 3 and len(ov["last_sync"]) == 4, ov

        for bad in (lambda: queries.gsc_performance(conn, group_by=["x; drop table"]),
                    lambda: queries.gsc_performance(conn, order_by="clicks; drop"),
                    lambda: queries.gsc_performance(conn, preset="gestern")):
            try:
                bad()
            except queries.QueryError:
                pass
            else:
                raise AssertionError("ungültige Eingabe wurde nicht abgewiesen")
        out = queries.gsc_performance(conn, group_by=["query"], limit=2)
        assert out["truncated"] is True and len(out["rows"]) == 2

    # ---------------------------------------------------------------- MCP über HTTP
    asyncio.run(check_mcp())
    print("ALLE TESTS OK")


async def check_mcp():
    import httpx
    import uvicorn
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from app import server

    srv = uvicorn.Server(uvicorn.Config(server.build_app(), host="127.0.0.1", port=8765, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.05)
    try:
        token = os.environ["MCP_TOKEN"]
        async with httpx.AsyncClient() as http:
            assert (await http.get("http://127.0.0.1:8765/healthz")).status_code == 200
            assert (await http.post("http://127.0.0.1:8765/mcp", json={})).status_code == 404
            assert (await http.post("http://127.0.0.1:8765/mcp/falsch", json={})).status_code == 404

        for url, headers in ((f"http://127.0.0.1:8765/mcp/{token}", None),
                             ("http://127.0.0.1:8765/mcp", {"Authorization": f"Bearer {token}"})):
            async with httpx.AsyncClient(headers=headers) as http:
                async with streamable_http_client(url, http_client=http) as streams:
                    read, write = streams[0], streams[1]
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        names = sorted(t.name for t in tools.tools)
                        assert names == ["analytics_key_events", "analytics_landing_pages", "bing_backlinks",
                                         "bing_performance", "search_performance", "search_performance_change",
                                         "sources_overview"], names
                        res = await session.call_tool("search_performance",
                                                      {"group_by": ["site"], "preset": "last_28d"})
                        payload = res.structured_content or json.loads(res.content[0].text)
                        assert payload["rows"][0]["site"] == "sc-domain:stick.at", payload
                        res = await session.call_tool("search_performance", {"group_by": ["nope"]})
                        assert res.is_error, res
        print("MCP über HTTP OK (Pfad-Token und Bearer)")
    finally:
        srv.should_exit = True
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
