"""In der Oberfläche gepflegte Einstellungen (Anlage, Tarife).

Beim ersten Start werden sie aus den (alten) Umgebungsvariablen vorbelegt,
danach gilt nur noch, was in der Datenbank steht.
"""
from __future__ import annotations

import json
from datetime import date

from . import db
from .config import settings

SYSTEM_DEFAULTS = {"name": "Meine PV-Anlage", "pv_kwp": 0.0, "battery_kwh": 0.0,
                   "bidding_zone": "DE-LU"}
TARIFF_FIELDS = ("valid_from", "mode", "import_ct", "surcharge_ct", "vat", "feed_in_ct")


def seed() -> None:
    s = settings()
    if not db.query("SELECT 1 FROM kv WHERE key = 'system'"):
        set_system({"name": s.system_name, "pv_kwp": s.pv_kwp, "battery_kwh": s.battery_kwh,
                    "bidding_zone": s.price_bidding_zone})
    if not db.query("SELECT 1 FROM tariffs LIMIT 1"):
        save_tariff({"valid_from": date(2000, 1, 1), "mode": s.price_mode,
                     "import_ct": s.price_fixed_ct_gross, "surcharge_ct": s.price_surcharge_ct_gross,
                     "vat": s.price_vat, "feed_in_ct": s.feed_in_ct})


# ---------------------------------------------------------------- Anlage
def system() -> dict:
    rows = db.query("SELECT value FROM kv WHERE key = 'system'")
    return SYSTEM_DEFAULTS | (rows[0]["value"] if rows else {})


def set_system(values: dict) -> dict:
    merged = system() | {k: v for k, v in values.items() if k in SYSTEM_DEFAULTS}
    db.execute("INSERT INTO kv (key, value) VALUES ('system', %s) "
               "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (json.dumps(merged),))
    return merged


# ---------------------------------------------------------------- Tarife
def tariffs() -> list[dict]:
    return db.query("SELECT * FROM tariffs ORDER BY valid_from")


def save_tariff(t: dict) -> None:
    db.execute("""
        INSERT INTO tariffs (valid_from, mode, import_ct, surcharge_ct, vat, feed_in_ct)
        VALUES (%(valid_from)s, %(mode)s, %(import_ct)s, %(surcharge_ct)s, %(vat)s, %(feed_in_ct)s)
        ON CONFLICT (valid_from) DO UPDATE SET mode=EXCLUDED.mode, import_ct=EXCLUDED.import_ct,
          surcharge_ct=EXCLUDED.surcharge_ct, vat=EXCLUDED.vat, feed_in_ct=EXCLUDED.feed_in_ct""",
               {k: t[k] for k in TARIFF_FIELDS})


def delete_tariff(valid_from: date) -> None:
    if len(tariffs()) <= 1:
        raise ValueError("Mindestens ein Tarif muss bestehen bleiben")
    db.execute("DELETE FROM tariffs WHERE valid_from = %s", (valid_from,))


def tariff_for(day: date) -> dict:
    """Gültiger Tarif an einem Tag; vor dem ersten Tarif gilt der früheste."""
    ts = tariffs()
    current = ts[0]
    for t in ts:
        if t["valid_from"] <= day:
            current = t
    return current


def tariff_join(ts_expr: str = "e.ts") -> str:
    """SQL-Join, der jeder Zeile den gültigen Tarif als `t` zuordnet."""
    tz = settings().tz.replace("'", "")
    d = f"({ts_expr} AT TIME ZONE '{tz}')::date"
    return f"""LEFT JOIN LATERAL (
        SELECT * FROM tariffs tf
        ORDER BY (tf.valid_from <= {d}) DESC,
                 CASE WHEN tf.valid_from <= {d} THEN tf.valid_from END DESC NULLS LAST,
                 tf.valid_from ASC
        LIMIT 1) t ON true"""


def any_dynamic() -> bool:
    return bool(db.query("SELECT 1 FROM tariffs WHERE mode = 'dynamic' LIMIT 1"))


def first_dynamic() -> date | None:
    r = db.query("SELECT min(valid_from) AS d FROM tariffs WHERE mode = 'dynamic'")
    return r[0]["d"] if r else None
