from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from importlib import resources

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, eebus_api, imports, prices
from .config import settings

app = FastAPI(title="Heimstrom")
app.include_router(imports.router)
app.include_router(eebus_api.router)


@app.on_event("startup")
def _startup() -> None:
    db.migrate()


# ---------------------------------------------------------------- Hilfen
def _bounds(period: str, d: date) -> tuple[datetime, datetime, str]:
    tz = settings().zone
    if period == "day":
        a, b, step = d, d + timedelta(days=1), "15 minutes"
    elif period == "week":
        a = d - timedelta(days=d.weekday())
        b, step = a + timedelta(days=7), "1 day"
    elif period == "month":
        a = d.replace(day=1)
        b = (a + timedelta(days=32)).replace(day=1)
        step = "1 day"
    elif period == "year":
        a, b, step = d.replace(month=1, day=1), d.replace(year=d.year + 1, month=1, day=1), "1 month"
    else:
        raise HTTPException(400, "period muss day|week|month|year sein")
    return datetime.combine(a, time(0), tz), datetime.combine(b, time(0), tz), step


def _price_join() -> str:
    return """LEFT JOIN LATERAL (
        SELECT ct_net FROM spot_prices sp WHERE sp.ts <= e.ts ORDER BY sp.ts DESC LIMIT 1
    ) p ON true"""


TOTALS = """
WITH e AS (
  -- Einträge, die länger als der Zeitraum sind oder über dessen Grenzen reichen
  -- (Monatswerte, nachgetragene Ausfälle), werden anteilig nach Zeit gezählt.
  SELECT ts, pv_wh*f AS pv_wh, house_wh*f AS house_wh, grid_import_wh*f AS grid_import_wh,
         grid_export_wh*f AS grid_export_wh, bat_charge_wh*f AS bat_charge_wh,
         bat_discharge_wh*f AS bat_discharge_wh
  FROM (
    SELECT *, CASE WHEN duration_s <= 900 THEN 1.0 ELSE
           EXTRACT(EPOCH FROM LEAST(ts + make_interval(secs => duration_s), %(b)s)
                              - GREATEST(ts, %(a)s)) / duration_s END AS f
    FROM energy_15m
    WHERE ts < %(b)s AND ts > %(a)s - interval '400 days'
      AND ts + make_interval(secs => duration_s) > %(a)s
  ) x
)
SELECT COALESCE(SUM(pv_wh),0)/1000 AS pv, COALESCE(SUM(house_wh),0)/1000 AS house,
       COALESCE(SUM(grid_import_wh),0)/1000 AS grid_import,
       COALESCE(SUM(grid_export_wh),0)/1000 AS grid_export,
       COALESCE(SUM(bat_charge_wh),0)/1000 AS bat_charge,
       COALESCE(SUM(bat_discharge_wh),0)/1000 AS bat_discharge,
       COALESCE(SUM(GREATEST(pv_wh - grid_export_wh - bat_charge_wh, 0)),0)/1000 AS direct,
       COALESCE(SUM(grid_import_wh/1000 * {price}),0)/100 AS cost_eur,
       COALESCE(SUM(GREATEST(house_wh - grid_import_wh, 0)/1000 * {price}),0)/100 AS savings_eur
FROM e {join}
"""


def _totals(a: datetime, b: datetime) -> dict:
    sql = TOTALS.format(price=prices.price_sql(), join=_price_join())
    t = db.query(sql, {"a": a, "b": b})[0]
    s = settings()
    t["revenue_eur"] = t["grid_export"] * s.feed_in_ct / 100
    t["self_consumption"] = max(t["pv"] - t["grid_export"], 0)
    t["autarky"] = (1 - t["grid_import"] / t["house"]) if t["house"] else None
    t["self_consumption_rate"] = (t["self_consumption"] / t["pv"]) if t["pv"] else None
    t["avg_price_ct"] = (t["cost_eur"] * 100 / t["house"]) if t["house"] else None
    t["avg_price_without_ct"] = ((t["cost_eur"] + t["savings_eur"]) * 100 / t["house"]) if t["house"] else None
    return t


# ---------------------------------------------------------------- Endpunkte
@app.get("/api/info")
def info():
    s = settings()
    return {"name": s.system_name, "pv_kwp": s.pv_kwp, "battery_kwh": s.battery_kwh,
            "driver": s.driver, "feed_in_ct": s.feed_in_ct, "price_mode": s.price_mode,
            "price_vat": s.price_vat, "price_surcharge_ct_gross": s.price_surcharge_ct_gross,
            "price_fixed_ct_gross": s.price_fixed_ct_gross,
            "tz": s.tz}


@app.get("/api/live")
def live():
    rows = db.query("SELECT ts, pv_w, grid_w, battery_w, house_w, soc_pct FROM samples "
                    "ORDER BY ts DESC LIMIT 1")
    p = db.query("SELECT ct_net FROM spot_prices WHERE ts <= now() ORDER BY ts DESC LIMIT 1")
    sample = rows[0] if rows else None
    online = bool(sample and datetime.now(timezone.utc) - sample["ts"] < timedelta(minutes=3))
    return {"sample": sample, "online": online,
            "price_ct": prices.gross_ct(p[0]["ct_net"] if p else None)}


@app.get("/api/summary")
def summary(period: str = "day", d: date | None = Query(None, alias="date")):
    d = d or datetime.now(settings().zone).date()
    a, b, step = _bounds(period, d)
    tz = settings().tz
    if period == "day":
        series = db.query("""
            SELECT ts, pv_wh*4 AS pv_w, house_wh*4 AS house_w,
                   (grid_import_wh-grid_export_wh)*4 AS grid_w,
                   (bat_discharge_wh-bat_charge_wh)*4 AS battery_w, soc_pct
            FROM energy_15m WHERE ts >= %(a)s AND ts < %(b)s AND duration_s = 900 ORDER BY ts""", {"a": a, "b": b})
    else:
        series = db.query(f"""
            SELECT time_bucket('{step}', ts, %(tz)s) AS ts,
                   SUM(pv_wh)/1000 AS pv, SUM(house_wh)/1000 AS house,
                   SUM(grid_import_wh)/1000 AS grid_import, SUM(grid_export_wh)/1000 AS grid_export,
                   SUM(bat_charge_wh)/1000 AS bat_charge, SUM(bat_discharge_wh)/1000 AS bat_discharge
            FROM energy_15m WHERE ts >= %(a)s AND ts < %(b)s GROUP BY 1 ORDER BY 1""",
            {"a": a, "b": b, "tz": tz})
    notes = db.query("""SELECT ts, duration_s, note FROM energy_15m
                        WHERE note IS NOT NULL AND ts < %(b)s
                          AND ts + make_interval(secs => duration_s) > %(a)s ORDER BY ts""",
                     {"a": a, "b": b})
    return {"period": period, "from": a, "to": b, "totals": _totals(a, b), "series": series,
            "notes": notes}


@app.get("/api/daily")
def daily(days: int = 7):
    tz = settings().zone
    end = datetime.combine(datetime.now(tz).date() + timedelta(days=1), time(0), tz)
    start = end - timedelta(days=days)
    return db.query("""
        SELECT time_bucket('1 day', ts, %(tz)s) AS day,
               SUM(pv_wh)/1000 AS pv, SUM(house_wh)/1000 AS house
        FROM energy_15m WHERE ts >= %(a)s AND ts < %(b)s GROUP BY 1 ORDER BY 1""",
        {"a": start, "b": end, "tz": settings().tz})


@app.get("/api/prices")
def price_curve(range_: str = Query("today", alias="range")):
    tz = settings().zone
    today = datetime.now(tz).date()
    a, b = {
        "today": (today, today + timedelta(days=1)),
        "tomorrow": (today + timedelta(days=1), today + timedelta(days=2)),
        "7d": (today - timedelta(days=6), today + timedelta(days=1)),
        "30d": (today - timedelta(days=29), today + timedelta(days=1)),
    }.get(range_, (today, today + timedelta(days=1)))
    rows = db.query("SELECT ts, ct_net FROM spot_prices WHERE ts >= %s AND ts < %s ORDER BY ts",
                    (datetime.combine(a, time(0), tz), datetime.combine(b, time(0), tz)))
    return [{"ts": r["ts"], "ct": prices.gross_ct(r["ct_net"])} for r in rows]


# ---------------------------------------------------------------- Steuerbericht
TAX_COLUMNS = [
    ("month", "Monat"), ("pv", "PV-Erzeugung kWh"), ("grid_export", "Einspeisung kWh"),
    ("self_consumption", "Eigenverbrauch kWh"), ("direct", "davon Direktverbrauch kWh"),
    ("bat_charge", "Batterie-Ladung kWh"), ("bat_discharge", "Batterie-Entladung kWh"),
    ("grid_import", "Netzbezug kWh"), ("house", "Hausverbrauch kWh"),
    ("revenue_eur", "Einspeisevergütung EUR"), ("cost_eur", "Netzbezugskosten EUR"),
]


def _tax_rows(year: int) -> list[dict]:
    tz = settings().zone
    rows = []
    for m in range(1, 13):
        a = datetime(year, m, 1, tzinfo=tz)
        b = datetime(year + (m == 12), m % 12 + 1, 1, tzinfo=tz)
        t = _totals(a, b)
        t["month"] = f"{year}-{m:02d}"
        rows.append(t)
    total = {k: sum(r[k] for r in rows) for k, _ in TAX_COLUMNS if k != "month"}
    total["month"] = f"{year} gesamt"
    rows.append(total)
    return rows


@app.get("/api/tax")
def tax(year: int):
    return {"columns": TAX_COLUMNS, "rows": _tax_rows(year),
            "feed_in_ct": settings().feed_in_ct,
            "sources": db.query("""SELECT source, min(ts) AS von, max(ts) AS bis, count(*) AS viertelstunden
                                   FROM energy_15m WHERE ts >= %s AND ts < %s GROUP BY source""",
                                (datetime(year, 1, 1, tzinfo=settings().zone),
                                 datetime(year + 1, 1, 1, tzinfo=settings().zone)))}


@app.get("/api/tax.csv")
def tax_csv(year: int):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([label for _, label in TAX_COLUMNS])
    for r in _tax_rows(year):
        w.writerow([r["month"]] + [f"{r[k]:.2f}".replace(".", ",") for k, _ in TAX_COLUMNS[1:]])
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="pv-jahresbericht-{year}.csv"'})


# ---------------------------------------------------------------- Oberfläche
_static = resources.files("heimstrom").joinpath("static")
app.mount("/static", StaticFiles(directory=str(_static)), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    return _static.joinpath("index.html").read_text()
