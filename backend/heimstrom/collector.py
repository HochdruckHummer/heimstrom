"""Liest zyklisch den Treiber, speichert Momentaufnahmen und verdichtet
sie zu 15-Minuten-Energiewerten. Holt außerdem stündlich die Börsenpreise."""
from __future__ import annotations

import json
import logging
import time

from . import db, prices
from .config import settings
from .drivers import load

log = logging.getLogger("collector")

INSERT_SAMPLE = """
INSERT INTO samples (ts, pv_w, grid_w, battery_w, house_w, soc_pct, extra)
VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (ts) DO NOTHING
"""

# Zeitgewichtete Integration: jede Momentaufnahme gilt bis zur nächsten,
# höchstens aber 60 s (damit Ausfälle nicht hochgerechnet werden).
AGGREGATE = """
WITH s AS (
  SELECT ts, pv_w, grid_w, battery_w, house_w, soc_pct,
         LEAST(EXTRACT(EPOCH FROM (LEAD(ts) OVER (ORDER BY ts) - ts)), 60) / 3600.0 AS dt_h
  FROM samples WHERE ts >= now() - interval '45 minutes'
), b AS (
  SELECT time_bucket('15 minutes', ts) AS bucket,
         SUM(GREATEST(pv_w, 0) * dt_h)          AS pv_wh,
         SUM(GREATEST(house_w, 0) * dt_h)       AS house_wh,
         SUM(GREATEST(grid_w, 0) * dt_h)        AS grid_import_wh,
         SUM(GREATEST(-grid_w, 0) * dt_h)       AS grid_export_wh,
         SUM(GREATEST(-battery_w, 0) * dt_h)    AS bat_charge_wh,
         SUM(GREATEST(battery_w, 0) * dt_h)     AS bat_discharge_wh,
         last(soc_pct, ts)                      AS soc_pct
  FROM s WHERE dt_h IS NOT NULL
  GROUP BY 1
)
INSERT INTO energy_15m AS e (ts, pv_wh, house_wh, grid_import_wh, grid_export_wh,
                             bat_charge_wh, bat_discharge_wh, soc_pct, source)
SELECT bucket, COALESCE(pv_wh,0), COALESCE(house_wh,0), COALESCE(grid_import_wh,0),
       COALESCE(grid_export_wh,0), COALESCE(bat_charge_wh,0), COALESCE(bat_discharge_wh,0),
       soc_pct, %(source)s
FROM b
WHERE bucket >= (SELECT min(time_bucket('15 minutes', ts)) + interval '15 minutes' FROM s)
   OR (SELECT min(ts) FROM samples) >= now() - interval '45 minutes'
ON CONFLICT (ts) DO UPDATE SET
  pv_wh=EXCLUDED.pv_wh, house_wh=EXCLUDED.house_wh,
  grid_import_wh=EXCLUDED.grid_import_wh, grid_export_wh=EXCLUDED.grid_export_wh,
  bat_charge_wh=EXCLUDED.bat_charge_wh, bat_discharge_wh=EXCLUDED.bat_discharge_wh,
  soc_pct=EXCLUDED.soc_pct, source=EXCLUDED.source
"""


# Importierte Tages-/Stundenwerte, die mit neuen eigenen Messungen überlappen,
# werden ersetzt (sonst doppelt gezählt). Monatswerte bleiben stehen; die
# Oberfläche warnt dann (siehe imports.overview).
DELETE_IMPORTED_OVERLAP = """
DELETE FROM energy_15m e
WHERE e.source <> %(source)s AND e.duration_s > 900 AND e.duration_s <= 86400
  AND e.ts > now() - interval '2 days'
  AND e.ts + make_interval(secs => e.duration_s) >
      (SELECT min(ts) FROM samples WHERE ts >= now() - interval '45 minutes')
"""


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = settings()
    db.migrate()
    driver = load(s.driver)
    source = "demo" if s.driver == "demo" else "local"
    log.info("Treiber: %s, Intervall: %ss", driver.name, s.poll_seconds)

    last_agg = last_price = float("-inf")
    while True:
        started = time.monotonic()
        try:
            smp = driver.read().complete()
            db.execute(INSERT_SAMPLE, (smp.ts, smp.pv_w, smp.grid_w, smp.battery_w,
                                       smp.house_w, smp.soc_pct,
                                       json.dumps(smp.extra) if smp.extra else None))
        except Exception:
            log.exception("Lesen fehlgeschlagen")

        now = time.monotonic()
        if now - last_agg >= 60:
            try:
                db.execute(DELETE_IMPORTED_OVERLAP, {"source": source})
                db.execute(AGGREGATE, {"source": source})
                last_agg = now
            except Exception:
                log.exception("Verdichtung fehlgeschlagen")
        if s.price_mode == "dynamic" and now - last_price >= 3600:
            try:
                prices.refresh()
                last_price = now
            except Exception:
                log.exception("Preisabruf fehlgeschlagen")
                last_price = now - 3000  # in 10 min erneut versuchen

        time.sleep(max(0.5, s.poll_seconds - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
