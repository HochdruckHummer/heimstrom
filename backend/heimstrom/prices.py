"""Day-Ahead-Börsenpreise (Energy-Charts, Quelle: Bundesnetzagentur/SMARD, CC BY 4.0)
und Umrechnung in den Endkundenpreis."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx

from . import db
from .config import settings

URL = "https://api.energy-charts.info/price"


def fetch(start: date, end: date) -> int:
    s = settings()
    r = httpx.get(URL, timeout=30, params={
        "bzn": s.price_bidding_zone,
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
    if last:
        start = max(start, last.astimezone(settings().zone).date())
    fetch(start, today + timedelta(days=2))


def gross_ct(spot_ct_net: float | None) -> float:
    """Endkundenpreis brutto in ct/kWh."""
    s = settings()
    if s.price_mode == "fixed" or spot_ct_net is None:
        return s.price_fixed_ct_gross if s.price_mode == "fixed" else _fallback()
    return spot_ct_net * (1 + s.price_vat) + s.price_surcharge_ct_gross


def _fallback() -> float:
    s = settings()
    return s.price_surcharge_ct_gross + 10 * (1 + s.price_vat)


# SQL-Ausdruck für den Bruttopreis einer Viertelstunde (Join auf spot_prices p)
def price_sql() -> str:
    s = settings()
    if s.price_mode == "fixed":
        return f"{s.price_fixed_ct_gross}::float8"
    return (f"COALESCE(p.ct_net * {1 + s.price_vat} + {s.price_surcharge_ct_gross}, "
            f"{_fallback()})")
