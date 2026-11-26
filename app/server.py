"""MCP-Server: liest die gesammelten Daten. Nur Lesezugriffe.

Erreichbar unter https://<MCP_PUBLIC_HOST>/mcp/<MCP_TOKEN>
oder unter https://<MCP_PUBLIC_HOST>/mcp mit Header 'Authorization: Bearer <MCP_TOKEN>'.
"""
from __future__ import annotations

import hmac
import logging
from typing import Annotated, Literal

import uvicorn
from pydantic import Field

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import config, db, setup
from . import queries as qmod

log = logging.getLogger("server")
cfg = config.load()

INSTRUCTIONS = """\
Datendienst von HTC / stick.at: organische Suchdaten (Google Search Console, Bing Webmaster)
und Website-Nutzung (Google Analytics 4), täglich gesammelt und dauerhaft gespeichert.
Beginne mit sources_overview, um zu sehen, welche Properties es gibt und bis wann Daten vorliegen.
Google-Daten haben 2–3 Tage Verzögerung; ohne date_to endet ein Zeitraum am letzten Tag mit Daten.
Alle Werkzeuge geben {columns, rows, truncated, period} zurück.
"""

mcp = MCPServer(name="htc-datendienst", title="HTC Datendienst", instructions=INSTRUCTIONS, version="1.0.0")
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Sites = Annotated[list[str] | None, Field(description="Properties, z. B. ['sc-domain:stick.at']. Leer = alle.")]
Preset = Annotated[str | None, Field(description="Zeitraum wie last_28d, last_12w, last_16m. Standard last_28d.")]
DateFrom = Annotated[str | None, Field(description="Startdatum YYYY-MM-DD (statt preset)")]
DateTo = Annotated[str | None, Field(description="Enddatum YYYY-MM-DD; leer = letzter Tag mit Daten")]
Limit = Annotated[int | None, Field(description="Höchstzahl Zeilen, Standard 500, maximal 5000")]


def _with_conn(fn, **kwargs) -> dict:
    with qmod.connect(cfg.database_url) as conn:
        try:
            return fn(conn, **kwargs)
        except qmod.QueryError as exc:
            return {"error": str(exc)}


@mcp.tool(annotations=READ)
def sources_overview() -> dict:
    """Welche Properties es gibt, ab und bis wann Daten vorliegen, und wie der letzte Abruf je Quelle lief."""
    return _with_conn(qmod.sources_overview)


@mcp.tool(annotations=READ)
def search_performance(
    sites: Sites = None,
    preset: Preset = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    group_by: Annotated[list[Literal["date", "week", "month", "site", "query", "page", "device", "country"]] | None,
                        Field(description="Gruppierung, Standard ['date']")] = None,
    query_contains: Annotated[str | None, Field(description="Nur Suchanfragen, die diesen Text enthalten")] = None,
    queries: Annotated[list[str] | None, Field(description="Nur genau diese Suchanfragen (Groß-/Kleinschreibung egal), z. B. ['stickerei wien']")] = None,
    page_contains: Annotated[str | None, Field(description="Nur URLs, die diesen Text enthalten")] = None,
    device: Annotated[Literal["DESKTOP", "MOBILE", "TABLET"] | None, Field(description="Gerätetyp")] = None,
    country: Annotated[str | None, Field(description="Ländercode ISO-3, klein, z. B. 'aut', 'deu'")] = None,
    min_impressions: Annotated[int | None, Field(description="Nur Gruppen mit mindestens so vielen Impressionen")] = None,
    order_by: Annotated[str | None, Field(description="clicks, impressions, ctr_pct, position oder eine Gruppierung; '-' davor kehrt um")] = None,
    limit: Limit = None,
) -> dict:
    """Google-Search-Console-Leistung: Klicks, Impressionen, CTR (%) und Ø Position (nach Impressionen gewichtet).

    Nur nach Zeit und site gruppiert = exakte Summen der Search Console.
    Mit query/page/device/country = Detaildaten (ohne anonymisierte Suchanfragen, daher etwas kleinere Summen).
    """
    return _with_conn(qmod.gsc_performance, sites=sites, preset=preset, date_from=date_from, date_to=date_to,
                      group_by=group_by, query_contains=query_contains, queries=queries, page_contains=page_contains,
                      device=device, country=country, min_impressions=min_impressions, order_by=order_by,
                      limit=limit)


@mcp.tool(annotations=READ)
def search_performance_change(
    dimension: Annotated[Literal["site", "query", "page", "device", "country"],
                         Field(description="Wonach verglichen wird")] = "query",
    sites: Sites = None,
    days: Annotated[int, Field(description="Länge eines Zeitraums in Tagen, Standard 28")] = 28,
    date_to: DateTo = None,
    min_impressions: Annotated[int, Field(description="Mindest-Impressionen in einem der beiden Zeiträume")] = 20,
    order_by: Annotated[str, Field(description="clicks_change, impressions_change, position_change, clicks, impressions …; '-' davor = aufsteigend (z. B. '-clicks_change' für die größten Verlierer)")] = "clicks_change",
    limit: Limit = None,
) -> dict:
    """Gewinner und Verlierer: vergleicht die letzten `days` Tage mit den `days` Tagen davor (Google Search Console)."""
    return _with_conn(qmod.gsc_change, dimension=dimension, sites=sites, days=days, date_to=date_to,
                      min_impressions=min_impressions, order_by=order_by, limit=limit)


@mcp.tool(annotations=READ)
def bing_performance(
    sites: Annotated[list[str] | None, Field(description="Bing-Sites, z. B. ['https://www.stick.at/']. Leer = alle.")] = None,
    preset: Preset = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    group_by: Annotated[list[Literal["date", "week", "month", "site", "query", "page"]] | None,
                        Field(description="Gruppierung, Standard ['date']. 'query' und 'page' nicht zusammen.")] = None,
    text_contains: Annotated[str | None, Field(description="Filter auf Suchanfrage bzw. URL")] = None,
    min_impressions: Annotated[int | None, Field(description="Mindest-Impressionen je Gruppe")] = None,
    order_by: Annotated[str | None, Field(description="clicks, impressions, ctr_pct, avg_impression_position oder eine Gruppierung")] = None,
    limit: Limit = None,
) -> dict:
    """Bing-Leistung: Klicks, Impressionen, CTR. Tageswerte je Site; Suchanfragen und Seiten in Wochenblöcken."""
    return _with_conn(qmod.bing_performance, sites=sites, preset=preset, date_from=date_from, date_to=date_to,
                      group_by=group_by, text_contains=text_contains, min_impressions=min_impressions,
                      order_by=order_by, limit=limit)


@mcp.tool(annotations=READ)
def bing_backlinks(
    sites: Annotated[list[str] | None, Field(description="Bing-Sites. Leer = alle.")] = None,
    page_contains: Annotated[str | None, Field(description="Nur Zielseiten, deren URL diesen Text enthält")] = None,
    limit: Limit = None,
) -> dict:
    """Eingehende Links je Zielseite laut Bing (Stand des letzten Abrufs)."""
    return _with_conn(qmod.bing_links, sites=sites, page_contains=page_contains, limit=limit)


@mcp.tool(annotations=READ)
def analytics_landing_pages(
    properties: Annotated[list[str] | None, Field(description="GA4-Properties nach Namen, z. B. ['stick.at']. Leer = alle.")] = None,
    preset: Preset = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    group_by: Annotated[list[Literal["date", "week", "month", "property", "landing_page", "channel", "source", "medium"]] | None,
                        Field(description="Gruppierung, Standard ['date']")] = None,
    landing_contains: Annotated[str | None, Field(description="Nur Landingpages, die diesen Text enthalten")] = None,
    channel: Annotated[str | None, Field(description="Kanal laut GA4, z. B. 'Organic Search', 'Paid Search', 'Direct'")] = None,
    order_by: Annotated[str | None, Field(description="sessions, engaged_sessions, key_events, revenue, key_event_rate_pct oder eine Gruppierung")] = None,
    limit: Limit = None,
) -> dict:
    """Google Analytics 4: Sitzungen, engagierte Sitzungen, Schlüsselereignisse, Umsatz je Landingpage und Kanal."""
    return _with_conn(qmod.ga4_landing, properties=properties, preset=preset, date_from=date_from,
                      date_to=date_to, group_by=group_by, landing_contains=landing_contains, channel=channel,
                      order_by=order_by, limit=limit)


@mcp.tool(annotations=READ)
def analytics_key_events(
    properties: Annotated[list[str] | None, Field(description="GA4-Properties nach Namen. Leer = alle.")] = None,
    preset: Preset = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    group_by: Annotated[list[Literal["date", "week", "month", "property", "event_name", "landing_page", "channel"]] | None,
                        Field(description="Gruppierung, Standard ['event_name']")] = None,
    event_name: Annotated[str | None, Field(description="Nur dieses Ereignis, z. B. 'generate_lead'")] = None,
    landing_contains: Annotated[str | None, Field(description="Nur Landingpages, die diesen Text enthalten")] = None,
    channel: Annotated[str | None, Field(description="Kanal laut GA4, z. B. 'Organic Search'")] = None,
    limit: Limit = None,
) -> dict:
    """Google Analytics 4: Schlüsselereignisse (z. B. Anfragen, Käufe) nach Ereignis, Landingpage und Kanal."""
    return _with_conn(qmod.ga4_key_events, properties=properties, preset=preset, date_from=date_from,
                      date_to=date_to, group_by=group_by, event_name=event_name,
                      landing_contains=landing_contains, channel=channel, limit=limit)


class TokenGate:
    """Lässt nur Anfragen mit Token durch: /mcp/<token> (wird auf /mcp umgeschrieben) oder Bearer-Header."""

    def __init__(self, app, token: str):
        if len(token) < 24:
            raise SystemExit("MCP_TOKEN fehlt oder ist zu kurz (mindestens 24 Zeichen).")
        self.app = app
        self.token = token
        self.prefix = f"/mcp/{token}"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path == "/healthz":
            return await _plain(send, 200, b"ok")
        if path == f"/setup/{self.token}":
            return await setup.handle(scope, receive, send)
        if path == self.prefix or path.startswith(self.prefix + "/"):
            scope = dict(scope, path="/mcp" + path[len(self.prefix):], raw_path=None)
            return await self.app(scope, receive, send)
        if path == "/mcp" or path.startswith("/mcp/"):
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"").decode()
            if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:], self.token):
                return await self.app(scope, receive, send)
        return await _plain(send, 404, b"not found")


async def _plain(send, status: int, body: bytes):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def build_app():
    # Der Dienst ist öffentlich hinter Traefik und durch das Token geschützt. Der DNS-Rebinding-Schutz
    # ist für Server gedacht, die nur auf localhost laufen, und würde Aufrufe von Claude abweisen.
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return TokenGate(app, cfg.mcp_token)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db.apply_schema(cfg.database_url)
    uvicorn.run(build_app(), host="0.0.0.0", port=8000, proxy_headers=True, forwarded_allow_ips="*",
                access_log=False)  # kein Zugriffslog: das Token steht im Pfad


if __name__ == "__main__":
    main()
