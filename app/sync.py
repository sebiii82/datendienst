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
import time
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


def scheduler(cfg) -> None:
    tz = ZoneInfo(cfg.timezone)
    log.info("Erster Abruf beim Start (holt fehlende Historie automatisch nach)")
    run_all(cfg)
    while True:
        now = dt.datetime.now(tz)
        nxt = now.replace(hour=cfg.sync_hour, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += dt.timedelta(days=1)
        log.info("Nächster Abruf: %s", nxt.isoformat())
        time.sleep(max(60, (nxt - now).total_seconds()))
        run_all(cfg)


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
