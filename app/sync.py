"""Abruf der Daten.

    python -m app.sync run          # einmal alle Quellen aktualisieren
    python -m app.sync backfill     # alles neu holen (GSC 16 Monate, GA4 laut GA4_BACKFILL_DAYS)
    python -m app.sync scheduler    # Dauerbetrieb: täglich um SYNC_HOUR Uhr
    python -m app.sync run --only gsc
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, db
from .collectors import bing, ga4, gsc

log = logging.getLogger("sync")
SOURCES = {"gsc": gsc, "bing": bing, "ga4": ga4}


def run_all(cfg, backfill: bool = False, only: list[str] | None = None) -> None:
    today = dt.datetime.now(ZoneInfo(cfg.timezone)).date()
    with db.connect(cfg.database_url) as conn:
        for name, module in SOURCES.items():
            if only and name not in only:
                continue
            try:
                module.sync(conn, cfg, today, backfill=backfill)
            except Exception:  # noqa: BLE001 – andere Quellen trotzdem holen
                log.exception("Quelle %s fehlgeschlagen", name)


def _keys_stamp() -> tuple:
    keys = Path(os.getenv("KEYS_DIR", "/keys"))
    return tuple((p.name, p.stat().st_mtime) for p in sorted(keys.glob("*")) if p.is_file()) if keys.exists() else ()


def scheduler(cfg) -> None:
    tz = ZoneInfo(cfg.timezone)
    log.info("Erster Abruf beim Start (holt fehlende Historie automatisch nach)")
    run_all(cfg)
    stamp = _keys_stamp()
    nxt = _next_run(tz, cfg.sync_hour)
    log.info("Nächster Abruf: %s", nxt.isoformat())
    while True:
        time.sleep(60)
        if _keys_stamp() != stamp:
            stamp = _keys_stamp()
            log.info("Schlüssel geändert – Abruf startet")
            cfg = config.load()
            run_all(cfg)
        elif dt.datetime.now(tz) >= nxt:
            cfg = config.load()
            run_all(cfg)
            nxt = _next_run(tz, cfg.sync_hour)
            log.info("Nächster Abruf: %s", nxt.isoformat())


def _next_run(tz, hour: int) -> dt.datetime:
    now = dt.datetime.now(tz)
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return nxt if nxt > now else nxt + dt.timedelta(days=1)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run", "backfill", "scheduler"])
    parser.add_argument("--only", nargs="*", choices=list(SOURCES))
    args = parser.parse_args()
    cfg = config.load()
    db.apply_schema(cfg.database_url)
    if args.command == "scheduler":
        scheduler(cfg)
    else:
        run_all(cfg, backfill=args.command == "backfill", only=args.only)


if __name__ == "__main__":
    main()
