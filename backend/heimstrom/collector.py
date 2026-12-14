"""Liest zyklisch den Treiber, speichert Momentaufnahmen und verdichtet sie
zu 15-Minuten-Energiewerten.

Energieberechnung
  * Normalbetrieb: Leistung × Zeit zwischen zwei Momentaufnahmen (glatte Kurven).
  * Lücke (> GAP_S, z. B. Host aus, Gerät nicht verbunden): Die Energie der
    Ausfallzeit wird aus der Differenz der Zählerstände vor und nach der Lücke
    berechnet und als ein Eintrag mit Vermerk gespeichert. Ohne Zählerstände
    wird die Lücke nur vermerkt.
"""
from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import db, prices, store
from .config import settings
from .drivers import NoData, load

log = logging.getLogger("collector")

GAP_S = 120            # Abstand, ab dem eine Lücke vorliegt
MAX_POWER_DT_S = 60    # Leistungswert gilt höchstens so lange
WINDOW = timedelta(hours=2)   # Zeitraum, der bei jedem Lauf neu berechnet wird
MAX_PLAUSIBLE_W = 100_000     # Plausibilitätsgrenze für Zählerdifferenzen

COUNTERS = {  # Zählerstand-Spalte -> Energiefeld
    "pv_total_wh": "pv_wh",
    "grid_import_total_wh": "grid_import_wh",
    "grid_export_total_wh": "grid_export_wh",
    "bat_charge_total_wh": "bat_charge_wh",
    "bat_discharge_total_wh": "bat_discharge_wh",
}
LABELS = {"pv_wh": "PV", "grid_import_wh": "Netzbezug", "grid_export_wh": "Einspeisung",
          "bat_charge_wh": "Batterieladung", "bat_discharge_wh": "Batterieentladung"}
FIELDS = list(LABELS)

INSERT_SAMPLE = """
INSERT INTO samples (ts, pv_w, grid_w, battery_w, house_w, soc_pct,
                     pv_total_wh, grid_import_total_wh, grid_export_total_wh,
                     bat_charge_total_wh, bat_discharge_total_wh, extra)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (ts) DO NOTHING
"""

UPSERT_ENERGY = """
INSERT INTO energy_15m (ts, duration_s, pv_wh, house_wh, grid_import_wh, grid_export_wh,
                        bat_charge_wh, bat_discharge_wh, soc_pct, source, note)
VALUES (%(ts)s, %(duration_s)s, %(pv_wh)s, %(house_wh)s, %(grid_import_wh)s, %(grid_export_wh)s,
        %(bat_charge_wh)s, %(bat_discharge_wh)s, %(soc_pct)s, %(source)s, %(note)s)
ON CONFLICT (ts) DO UPDATE SET
  duration_s=EXCLUDED.duration_s, pv_wh=EXCLUDED.pv_wh, house_wh=EXCLUDED.house_wh,
  grid_import_wh=EXCLUDED.grid_import_wh, grid_export_wh=EXCLUDED.grid_export_wh,
  bat_charge_wh=EXCLUDED.bat_charge_wh, bat_discharge_wh=EXCLUDED.bat_discharge_wh,
  soc_pct=EXCLUDED.soc_pct, source=EXCLUDED.source, note=EXCLUDED.note
"""

# Importierte Tages-/Stundenwerte, die mit neuen eigenen Messungen überlappen,
# werden ersetzt (sonst doppelt gezählt). Monatswerte bleiben stehen; die
# Oberfläche warnt dann (siehe imports.overview).
DELETE_IMPORTED_OVERLAP = """
DELETE FROM energy_15m e
WHERE e.source NOT IN ('local', 'demo') AND e.duration_s > 900 AND e.duration_s <= 86400
  AND e.ts > %(since)s - interval '1 day'
  AND e.ts + make_interval(secs => e.duration_s) > %(since)s
"""


def _duration_text(seconds: float) -> str:
    m = round(seconds / 60)
    d, h, m = m // 1440, m % 1440 // 60, m % 60
    parts = [f"{d} Tag{'e' if d != 1 else ''}"] if d else []
    if h:
        parts.append(f"{h} Std.")
    if m and not d:
        parts.append(f"{m} Min.")
    return " ".join(parts) or "unter 1 Min."


def _bucket(ts: datetime) -> datetime:
    return ts.replace(minute=ts.minute - ts.minute % 15, second=0, microsecond=0)


def _empty() -> dict:
    return {f: 0.0 for f in FIELDS} | {"soc_pct": None}


def _power_energy(p: dict, dt_s: float) -> dict:
    """Energie aus der Leistung der Momentaufnahme p über dt_s Sekunden."""
    h = min(dt_s, MAX_POWER_DT_S) / 3600
    grid, bat = p["grid_w"] or 0, p["battery_w"] or 0
    return {
        "pv_wh": max(p["pv_w"] or 0, 0) * h,
        "grid_import_wh": max(grid, 0) * h,
        "grid_export_wh": max(-grid, 0) * h,
        "bat_charge_wh": max(-bat, 0) * h,
        "bat_discharge_wh": max(bat, 0) * h,
    }


def _counter_energy(p: dict, c: dict, dt_s: float) -> dict[str, float | None]:
    """Energie aus Zählerdifferenz; None, wenn nicht vorhanden oder unplausibel."""
    out: dict[str, float | None] = {}
    limit = MAX_PLAUSIBLE_W * dt_s / 3600
    for col, field in COUNTERS.items():
        a, b = p.get(col), c.get(col)
        d = None if a is None or b is None else b - a
        out[field] = d if d is not None and 0 <= d <= limit else None
    return out


def _house(e: dict) -> float:
    return max(e["pv_wh"] + e["grid_import_wh"] - e["grid_export_wh"]
               + e["bat_discharge_wh"] - e["bat_charge_wh"], 0.0)


def compute(samples: list[dict], window_start: datetime) -> tuple[dict, list[dict]]:
    """Berechnet 15-Minuten-Buckets ab window_start und Lücken-Einträge.
    `samples` ist zeitlich sortiert; der erste Eintrag darf vor window_start liegen."""
    buckets: dict[datetime, dict] = defaultdict(_empty)
    gaps: list[dict] = []
    for p, c in zip(samples, samples[1:]):
        dt = (c["ts"] - p["ts"]).total_seconds()
        if dt <= 0:
            continue
        if dt <= GAP_S:
            b = _bucket(p["ts"])
            if b < window_start:
                continue
            for k, v in _power_energy(p, dt).items():
                buckets[b][k] += v
            if p["soc_pct"] is not None:
                buckets[b]["soc_pct"] = p["soc_pct"]
        elif c["ts"] >= window_start:
            ce = _counter_energy(p, c, dt)
            missing = [LABELS[f] for f, v in ce.items() if v is None]
            mins = _duration_text(dt)
            if not missing:
                note = f"Ausfall ({mins}): aus Zählerständen nachgetragen"
            elif len(missing) < len(ce):
                note = f"Ausfall ({mins}): teilweise nachgetragen, es fehlen {', '.join(missing)}"
            else:
                note = f"Ausfall ({mins}): keine Zählerstände, Daten fehlen"
            gaps.append({f: (v or 0.0) for f, v in ce.items()}
                        | {"ts": p["ts"], "duration_s": int(dt), "soc_pct": c["soc_pct"], "note": note})
    for e in [*buckets.values(), *gaps]:
        e["house_wh"] = _house(e)
    return buckets, gaps


def aggregate(source: str, now: datetime | None = None) -> list[dict]:
    """Berechnet die letzten WINDOW neu. Gibt die gefundenen Lücken zurück."""
    now = now or datetime.now(timezone.utc)
    window_start = _bucket(now - WINDOW)
    prev = db.query("SELECT * FROM samples WHERE ts < %s ORDER BY ts DESC LIMIT 1", (window_start,))
    # Zeitstempel in der Zukunft (falsche Uhr) werden ignoriert
    rows = db.query("SELECT * FROM samples WHERE ts >= %s AND ts <= %s ORDER BY ts",
                    (window_start, now + timedelta(minutes=1)))
    if not rows:
        return []
    buckets, gaps = compute(prev + rows, window_start)
    db.execute(DELETE_IMPORTED_OVERLAP, {"since": rows[0]["ts"]})
    out = [e | {"ts": b, "duration_s": 900, "source": source, "note": None} for b, e in buckets.items()]
    out += [g | {"source": source} for g in gaps]
    if out:
        db.executemany(UPSERT_ENERGY, out)
    return gaps


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = settings()
    db.migrate()
    store.seed()
    driver = load(s.driver)
    source = "demo" if s.driver == "demo" else "local"
    log.info("Treiber: %s, Intervall: %ss", driver.name, s.poll_seconds)

    last_agg = last_price = float("-inf")
    nodata = False
    reported_gaps: set = set()
    while True:
        started = time.monotonic()
        try:
            smp = driver.read().complete()
            db.execute(INSERT_SAMPLE, (
                smp.ts, smp.pv_w, smp.grid_w, smp.battery_w, smp.house_w, smp.soc_pct,
                smp.pv_total_wh, smp.grid_import_total_wh, smp.grid_export_total_wh,
                smp.bat_charge_total_wh, smp.bat_discharge_total_wh,
                json.dumps(smp.extra) if smp.extra else None))
            if nodata:
                log.info("Wieder Daten vom Gerät")
            nodata = False
        except NoData as e:
            if not nodata:
                log.warning("%s – die Lücke wird später aus Zählerständen nachgetragen", e)
            nodata = True
        except Exception:
            log.exception("Lesen fehlgeschlagen")

        now = time.monotonic()
        if now - last_agg >= 60:
            try:
                for g in aggregate(source):
                    if g["ts"] not in reported_gaps:
                        reported_gaps.add(g["ts"])
                        log.warning("%s ab %s", g["note"], g["ts"].isoformat())
                last_agg = now
            except Exception:
                log.exception("Verdichtung fehlgeschlagen")
        if now - last_price >= 3600 and store.any_dynamic():
            try:
                prices.refresh()
                last_price = now
            except Exception:
                log.exception("Preisabruf fehlgeschlagen")
                last_price = now - 3000  # in 10 min erneut versuchen

        time.sleep(max(0.5, s.poll_seconds - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
