"""Day-Ahead-Börsenpreise (Energy-Charts, Quelle: Bundesnetzagentur/SMARD, CC BY 4.0)
und Umrechnung in den Endkundenpreis."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx

from . import db, store
from .config import settings

URL = "https://api.energy-charts.info/price"


def fetch(start: date, end: date) -> int:
    r = httpx.get(URL, timeout=30, params={
        "bzn": store.system()["bidding_zone"],
        "start": start.isoformat(),
        "end": end.isoformat(),
    })
    r.raise_for_status()
    body = r.json()
    rows = [
        (datetime.fromtimestamp(t, timezone.utc), p / 10)  # EUR/MWh -> ct/kWh
        for t, p in zip(body.get("unix_seconds", []), body.get("price", []))
        if p is not None
    ]
    db.executemany(
        "INSERT INTO spot_prices (ts, ct_net) VALUES (%s, %s) "
        "ON CONFLICT (ts) DO UPDATE SET ct_net = EXCLUDED.ct_net", rows)
    return len(rows)


def refresh() -> None:
    """Holt fehlende Preise: letzte 35 Tage bis morgen."""
    today = datetime.now(settings().zone).date()
    last = db.query("SELECT max(ts) AS m FROM spot_prices")[0]["m"]
    start = today - timedelta(days=35)
    first = store.first_dynamic()
    if first:
        start = max(start, first)
    if last:
        start = max(start, last.astimezone(settings().zone).date())
    fetch(start, today + timedelta(days=2))


def gross_ct(spot_ct_net: float | None, day: date | None = None) -> float:
    """Endkundenpreis brutto in ct/kWh nach dem an `day` gültigen Tarif."""
    t = store.tariff_for(day or datetime.now(settings().zone).date())
    if t["mode"] == "dynamic" and spot_ct_net is not None:
        return spot_ct_net * (1 + t["vat"]) + t["surcharge_ct"]
    return t["import_ct"]


# SQL-Ausdruck für den Bruttopreis einer Zeile (Joins: Tarif `t`, Börsenpreis `p`)
PRICE_SQL = """CASE WHEN t.mode = 'dynamic' THEN COALESCE(p.ct_net * (1 + t.vat) + t.surcharge_ct, t.import_ct)
                ELSE t.import_ct END"""


def spot_join(ts_expr: str = "e.ts") -> str:
    if not store.any_dynamic():
        return "LEFT JOIN LATERAL (SELECT NULL::float8 AS ct_net) p ON true"
    return f"""LEFT JOIN LATERAL (
        SELECT ct_net FROM spot_prices sp WHERE sp.ts <= {ts_expr} ORDER BY sp.ts DESC LIMIT 1
    ) p ON true"""
