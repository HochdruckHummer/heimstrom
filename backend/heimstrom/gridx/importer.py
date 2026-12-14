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
from datetime import datetime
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


UPSERT = """
INSERT INTO energy_15m (ts, pv_wh, house_wh, grid_import_wh, grid_export_wh,
                        bat_charge_wh, bat_discharge_wh, soc_pct, source)
VALUES (%(ts)s, %(pv_wh)s, %(house_wh)s, %(grid_import_wh)s, %(grid_export_wh)s,
        %(bat_charge_wh)s, %(bat_discharge_wh)s, %(soc_pct)s, %(source)s)
ON CONFLICT (ts) DO UPDATE SET
  pv_wh=EXCLUDED.pv_wh, house_wh=EXCLUDED.house_wh,
  grid_import_wh=EXCLUDED.grid_import_wh, grid_export_wh=EXCLUDED.grid_export_wh,
  bat_charge_wh=EXCLUDED.bat_charge_wh, bat_discharge_wh=EXCLUDED.bat_discharge_wh,
  soc_pct=EXCLUDED.soc_pct, source=EXCLUDED.source
WHERE energy_15m.source NOT IN ('local')
"""


def _store(rows: list[dict], source: str) -> int:
    for r in rows:
        r["source"] = source
    if rows:
        db.executemany(UPSERT, rows)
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
CSV_HELP = """Eine Zeile pro Intervall (z. B. 15 min, Stunde oder Tag), Trennzeichen ; oder ,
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


def import_csv(text: str) -> int:
    text = text.lstrip("﻿")
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,\t")
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames or []]
    if "zeit" not in reader.fieldnames:
        raise ValueError("Spalte 'zeit' fehlt. " + CSV_HELP)
    tz = settings().zone

    def val(s):
        s = (s or "").strip()
        if not s:
            return 0.0
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        return float(s)

    rows = []
    for line_no, r in enumerate(reader, start=2):
        try:
            ts = datetime.fromisoformat(r["zeit"].strip().replace(" ", "T", 1))
        except ValueError:
            raise ValueError(f"Zeile {line_no}: Zeit '{r['zeit']}' nicht lesbar")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=tz)
        row = {"ts": ts, "soc_pct": val(r["soc_pct"]) if r.get("soc_pct") else None}
        for col, field in CSV_COLS.items():
            row[field] = val(r.get(col)) * 1000
        rows.append(row)
    return _store(rows, "import")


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
