"""Importiert historische Daten in energy_15m.

Quellen:
  * gridX-Rohdaten (JSON je Tag, aus export.py oder als ZIP hochgeladen)
  * allgemeines CSV (siehe CSV_HELP)

VORLÄUFIG: Die Feldbelegung der gridX-Historie ist öffentlich nicht
dokumentiert. Die Zuordnung in `map_bucket` ist begründet geraten und wird
gegen echte Exporte geprüft. Die Rohdaten bleiben immer erhalten, ein
erneuter Import mit korrigierter Zuordnung ist jederzeit möglich.

Kommandozeile:
    python -m heimstrom.gridx.importer --inspect 2026-11-24
    python -m heimstrom.gridx.importer
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import zipfile
from datetime import datetime, timedelta
from statistics import median
from pathlib import Path

from .. import db
from ..config import settings

RAW_DIR = Path("/data/gridx-raw")

# Annahme: Messwerte je 15-Min-Bucket sind mittlere Leistung in W.
# Energie (Wh) = W * 0.25 h. Wird nach Prüfung ggf. angepasst.
WH_FACTOR = 0.25


def _num(d: dict, *keys, default=0.0):
    for k in keys:
        cur = d
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if isinstance(cur, (int, float)):
            return float(cur)
    return default


def map_bucket(m: dict) -> dict:
    pv = _num(m, "photovoltaic", "production")
    grid = _num(m, "grid")                       # >0 Bezug, <0 Einspeisung
    bat = _num(m, "battery.power")               # >0 Entladung, <0 Ladung (Annahme)
    house = _num(m, "totalConsumption", "consumption")
    soc = _num(m, "battery.stateOfCharge", default=None)
    if soc is not None and soc <= 1:
        soc *= 100
    return {
        "ts": datetime.fromisoformat(m["measuredAt"].replace("Z", "+00:00")),
        "pv_wh": max(pv, 0) * WH_FACTOR,
        "house_wh": max(house, 0) * WH_FACTOR,
        "grid_import_wh": max(grid, 0) * WH_FACTOR,
        "grid_export_wh": max(-grid, 0) * WH_FACTOR,
        "bat_charge_wh": max(-bat, 0) * WH_FACTOR,
        "bat_discharge_wh": max(bat, 0) * WH_FACTOR,
        "soc_pct": soc,
    }


# Vorhandene importierte Einträge, die den Zeitraum überlappen, werden ersetzt
# (z. B. Monatswert durch Tageswerte). Lokal gemessene Daten haben Vorrang:
# Zeiträume mit lokalen Messungen werden nicht überschrieben.
DELETE_OVERLAP = """
DELETE FROM energy_15m
WHERE source <> 'local'
  AND ts < %(end)s AND ts > %(ts)s - interval '32 days'
  AND ts + make_interval(secs => duration_s) > %(ts)s
  AND NOT EXISTS (SELECT 1 FROM energy_15m l WHERE l.source = 'local'
                  AND l.ts < %(end)s AND l.ts >= %(ts)s)
"""

INSERT = """
INSERT INTO energy_15m (ts, duration_s, pv_wh, house_wh, grid_import_wh, grid_export_wh,
                        bat_charge_wh, bat_discharge_wh, soc_pct, source)
SELECT %(ts)s, %(duration_s)s, %(pv_wh)s, %(house_wh)s, %(grid_import_wh)s, %(grid_export_wh)s,
       %(bat_charge_wh)s, %(bat_discharge_wh)s, %(soc_pct)s, %(source)s
WHERE NOT EXISTS (SELECT 1 FROM energy_15m l WHERE l.source = 'local'
                  AND l.ts < %(end)s AND l.ts >= %(ts)s)
ON CONFLICT (ts) DO NOTHING
"""


def _store(rows: list[dict], source: str) -> int:
    """Speichert Intervalle. Jede Zeile braucht ts; duration_s (Standard 900)."""
    for r in rows:
        r["source"] = source
        r.setdefault("duration_s", 900)
        r["end"] = r["ts"] + timedelta(seconds=r["duration_s"])
    if rows:
        with db.pool().connection() as conn, conn.transaction():
            with conn.cursor() as cur:
                cur.executemany(DELETE_OVERLAP, rows)
                cur.executemany(INSERT, rows)
    return len(rows)


# ---------------------------------------------------------------- gridX
def import_gridx_day(data: dict) -> int:
    ms = (data or {}).get("measurements") or []
    return _store([map_bucket(m) for m in ms if m.get("measuredAt")], "gridx")


def import_gridx_files(files) -> int:
    return sum(import_gridx_day(json.loads(Path(f).read_text())) for f in files)


def import_gridx_dir(root: Path = RAW_DIR) -> int:
    return import_gridx_files(sorted(root.glob("*/????-??-??.json")))


def import_zip(content: bytes) -> tuple[int, int]:
    """ZIP mit gridX-Tagesdateien. Legt sie zusätzlich unter RAW_DIR/upload ab.
    Gibt (Anzahl Dateien, Anzahl Viertelstunden) zurück."""
    target = RAW_DIR / "upload"
    target.mkdir(parents=True, exist_ok=True)
    files = n = 0
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        for name in sorted(z.namelist()):
            if not name.endswith(".json"):
                continue
            data = json.loads(z.read(name))
            if not isinstance(data, dict) or "measurements" not in data:
                continue
            (target / Path(name).name).write_text(json.dumps(data))
            n += import_gridx_day(data)
            files += 1
    return files, n


def field_overview(data: dict) -> dict:
    """Alle vorkommenden Felder eines Tages mit Beispielwert (zur Prüfung der Zuordnung)."""
    out: dict = {}

    def walk(prefix, v):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}" if prefix else k, x)
        elif isinstance(v, list):
            for i, x in enumerate(v[:3]):
                walk(f"{prefix}[{i}]", x)
        elif prefix not in out or (not out[prefix] and v):
            out[prefix] = v

    for m in (data or {}).get("measurements") or []:
        walk("", m)
    return out


# ---------------------------------------------------------------- CSV
CSV_HELP = """Unterstützt wird der CSV-Export aus dem gridX-Portal (Report → Export,
beliebige Auflösung). Alternativ ein eigenes Format:
Eine Zeile pro Intervall (z. B. 15 min, Stunde oder Tag), Trennzeichen ; oder ,
Spalten (Kopfzeile, Groß-/Kleinschreibung egal; nur 'zeit' ist Pflicht):
  zeit            Intervallbeginn, z. B. 2025-06-01 12:00 oder 2025-06-01T12:00:00+02:00
  pv_kwh          PV-Erzeugung
  verbrauch_kwh   Hausverbrauch
  bezug_kwh       Netzbezug
  einspeisung_kwh Einspeisung
  ladung_kwh      Batterie-Ladung
  entladung_kwh   Batterie-Entladung
  soc_pct         Ladezustand am Intervallende (optional)
Dezimalkomma und Dezimalpunkt werden erkannt."""

CSV_COLS = {
    "pv_kwh": "pv_wh", "verbrauch_kwh": "house_wh", "bezug_kwh": "grid_import_wh",
    "einspeisung_kwh": "grid_export_wh", "ladung_kwh": "bat_charge_wh",
    "entladung_kwh": "bat_discharge_wh",
}


# Export aus dem gridX-Portal (Report → Export): Werte in Wh, Zeit in UTC
GRIDX_CSV_COLS = {
    "pv (wh)": "pv_wh", "haushalt (wh)": "house_wh", "netzbezug (wh)": "grid_import_wh",
    "netzeinspeisung (wh)": "grid_export_wh", "batterieladung (wh)": "bat_charge_wh",
    "batterieentladung (wh)": "bat_discharge_wh",
}


def _val(s) -> float:
    s = (s or "").strip()
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return float(s)


def _durations(stamps: list[datetime]) -> list[int]:
    """Leitet die Länge jedes Intervalls aus den Zeitstempeln ab.
    Monatswerte (Abstand ≥ 27 Tage) bekommen echte Kalendermonate."""
    if len(stamps) < 2:
        return [900] * len(stamps)
    diffs = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
    step = median(diffs)
    tz = settings().zone
    if step >= 27 * 86400:
        out = []
        for ts in stamps:
            loc = ts.astimezone(tz)
            nxt = (loc.replace(day=1) + timedelta(days=32)).replace(day=1)
            out.append(int((nxt - loc).total_seconds()))
        return out
    return [int(step)] * len(stamps)


def import_csv(text: str) -> tuple[int, str]:
    """Importiert gridX-Portal-Export oder das allgemeine CSV-Format.
    Gibt (Anzahl Zeilen, Beschreibung) zurück."""
    text = text.lstrip("\ufeff")
    first = text.splitlines()[0] if text.strip() else ""
    dialect = csv.Sniffer().sniff(first, delimiters=";,\t")
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames or []]
    tz = settings().zone

    if "measuredat" in reader.fieldnames:
        kind, time_col, cols, factor = "gridX-Export", "measuredat", GRIDX_CSV_COLS, 1.0
        soc_col = "ladezustand der batterie"
    elif "zeit" in reader.fieldnames:
        kind, time_col, cols, factor = "CSV", "zeit", CSV_COLS, 1000.0
        soc_col = "soc_pct"
    else:
        raise ValueError("Unbekanntes CSV-Format: Spalte 'measuredAt' (gridX) oder 'zeit' fehlt. " + CSV_HELP)
    missing = [c for c in cols if c not in reader.fieldnames]
    if len(missing) == len(cols):
        raise ValueError("Keine bekannten Wertespalten gefunden. " + CSV_HELP)

    rows = []
    for line_no, r in enumerate(reader, start=2):
        raw = (r.get(time_col) or "").strip()
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T", 1))
        except ValueError:
            raise ValueError(f"Zeile {line_no}: Zeit '{raw}' nicht lesbar")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=tz)
        soc = r.get(soc_col)
        soc = _val(soc) if soc and soc.strip() else None
        if soc is not None and soc <= 1:
            soc *= 100
        row = {"ts": ts, "soc_pct": soc}
        for col, field in cols.items():
            row[field] = _val(r.get(col)) * factor
        rows.append(row)

    rows.sort(key=lambda r: r["ts"])
    for r, d in zip(rows, _durations([r["ts"] for r in rows])):
        r["duration_s"] = d
    n = _store(rows, "import")
    if not rows:
        return 0, f"{kind}: keine Zeilen gefunden"
    res = {900: "15 Minuten", 3600: "Stunden", 86400: "Tage"}.get(rows[0]["duration_s"],
          "Monate" if rows[0]["duration_s"] >= 27 * 86400 else f"{rows[0]['duration_s'] // 60} Minuten")
    a = rows[0]["ts"].astimezone(tz).date()
    b = (rows[-1]["ts"] + timedelta(seconds=rows[-1]["duration_s"] - 1)).astimezone(tz).date()
    return n, f"{kind}: {n} Zeilen ({res}) vom {a:%d.%m.%Y} bis {b:%d.%m.%Y} importiert"


# ---------------------------------------------------------------- CLI
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(RAW_DIR))
    ap.add_argument("--inspect", metavar="YYYY-MM-DD")
    args = ap.parse_args()
    root = Path(args.dir)
    if args.inspect:
        for f in root.glob(f"*/{args.inspect}.json"):
            print(f, json.dumps(field_overview(json.loads(f.read_text())), indent=2))
        return
    db.migrate()
    print(f"{import_gridx_dir(root)} Viertelstunden importiert")


if __name__ == "__main__":
    main()
