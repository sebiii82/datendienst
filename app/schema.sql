-- HTC-Datendienst: Schema. Wird beim Start idempotent angewendet.

CREATE TABLE IF NOT EXISTS sync_log (
    id          BIGSERIAL PRIMARY KEY,
    source      TEXT        NOT NULL,          -- gsc | bing | ga4
    target      TEXT        NOT NULL,          -- Property / Site
    date_from   DATE,
    date_to     DATE,
    rows        INTEGER     NOT NULL DEFAULT 0,
    status      TEXT        NOT NULL,          -- ok | error
    message     TEXT,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS sync_log_source_idx ON sync_log (source, target, started_at DESC);

-- Google Search Console: Summen je Tag und Property (exakt wie in der Search Console)
CREATE TABLE IF NOT EXISTS gsc_site_daily (
    site        TEXT    NOT NULL,
    date        DATE    NOT NULL,
    clicks      INTEGER NOT NULL,
    impressions INTEGER NOT NULL,
    position    DOUBLE PRECISION,
    PRIMARY KEY (site, date)
);

-- Google Search Console: Detail je Tag, Suchanfrage, Seite, Gerät, Land.
-- Anonymisierte Suchanfragen fehlen hier (Google gibt sie nicht heraus),
-- deshalb sind die Summen kleiner als in gsc_site_daily.
CREATE TABLE IF NOT EXISTS gsc_detail_daily (
    site        TEXT    NOT NULL,
    date        DATE    NOT NULL,
    query       TEXT    NOT NULL,
    page        TEXT    NOT NULL,
    device      TEXT    NOT NULL,
    country     TEXT    NOT NULL,
    clicks      INTEGER NOT NULL,
    impressions INTEGER NOT NULL,
    position    DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS gsc_detail_site_date_idx ON gsc_detail_daily (site, date);
CREATE INDEX IF NOT EXISTS gsc_detail_query_idx ON gsc_detail_daily (site, query);
CREATE INDEX IF NOT EXISTS gsc_detail_page_idx ON gsc_detail_daily (site, page);

-- Bing: Summen je Tag
CREATE TABLE IF NOT EXISTS bing_site_daily (
    site        TEXT    NOT NULL,
    date        DATE    NOT NULL,
    clicks      INTEGER NOT NULL,
    impressions INTEGER NOT NULL,
    PRIMARY KEY (site, date)
);

-- Bing: Suchanfragen bzw. Seiten in Wochenblöcken (so liefert Bing die Daten)
CREATE TABLE IF NOT EXISTS bing_query_weekly (
    site                    TEXT    NOT NULL,
    date                    DATE    NOT NULL,
    query                   TEXT    NOT NULL,
    clicks                  INTEGER NOT NULL,
    impressions             INTEGER NOT NULL,
    avg_click_position      DOUBLE PRECISION,
    avg_impression_position DOUBLE PRECISION,
    PRIMARY KEY (site, date, query)
);

CREATE TABLE IF NOT EXISTS bing_page_weekly (
    site                    TEXT    NOT NULL,
    date                    DATE    NOT NULL,
    page                    TEXT    NOT NULL,
    clicks                  INTEGER NOT NULL,
    impressions             INTEGER NOT NULL,
    avg_click_position      DOUBLE PRECISION,
    avg_impression_position DOUBLE PRECISION,
    PRIMARY KEY (site, date, page)
);

-- Bing: eingehende Links je Zielseite (Stand des letzten Abrufs)
CREATE TABLE IF NOT EXISTS bing_links (
    site       TEXT    NOT NULL,
    page       TEXT    NOT NULL,
    link_count INTEGER NOT NULL,
    fetched_on DATE    NOT NULL,
    PRIMARY KEY (site, page, fetched_on)
);

-- Google Analytics 4: Sitzungen je Tag, Landingpage und Kanal
CREATE TABLE IF NOT EXISTS ga4_landing_daily (
    property         TEXT    NOT NULL,
    date             DATE    NOT NULL,
    landing_page     TEXT    NOT NULL,
    channel          TEXT    NOT NULL,
    source           TEXT    NOT NULL,
    medium           TEXT    NOT NULL,
    sessions         INTEGER NOT NULL,
    engaged_sessions INTEGER NOT NULL,
    key_events       DOUBLE PRECISION NOT NULL,
    revenue          DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS ga4_landing_idx ON ga4_landing_daily (property, date);

-- Google Analytics 4: Schlüsselereignisse (Anfragen, Käufe …) je Tag, Ereignis, Landingpage, Kanal
CREATE TABLE IF NOT EXISTS ga4_key_events_daily (
    property     TEXT    NOT NULL,
    date         DATE    NOT NULL,
    event_name   TEXT    NOT NULL,
    landing_page TEXT    NOT NULL,
    channel      TEXT    NOT NULL,
    events       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ga4_key_events_idx ON ga4_key_events_daily (property, date);
