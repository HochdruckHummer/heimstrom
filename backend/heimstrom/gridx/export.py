"""Sichert die komplette gridX-Historie als Rohdaten (JSON) auf die Platte.

Nutzbar über die Oberfläche (Mehr → Daten importieren) oder per Kommandozeile:
    python -m heimstrom.gridx.export --since 2020-01-01

Pro Tag entsteht eine Datei  /data/gridx-raw/<system>/<YYYY-MM-DD>.json
mit der unveränderten API-Antwort in 15-Minuten-Auflösung.
Bereits vorhandene Tage werden übersprungen (außer heute und gestern),
das Ganze kann also jederzeit erneut laufen.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable

from ..config import settings
from .client import GridXClient

RAW_DIR = Path("/data/gridx-raw")

Progress = Callable[[str, float | None], None]


def export_all(client: GridXClient, since: date, out: Path = RAW_DIR,
               progress: Progress = lambda msg, frac: print(msg, flush=True),
               cancelled: Callable[[], bool] = lambda: False) -> list[Path]:
    """Lädt alle Tage ab `since` herunter. Gibt die Liste der Tagesdateien zurück."""
    tz = settings().zone
    out.mkdir(parents=True, exist_ok=True)
    systems = client.systems()
    (out / "systems.json").write_text(json.dumps(systems, indent=2))
    progress(f"{len(systems)} Anlage(n) gefunden", 0.0)

    today = datetime.now(tz).date()
    total_days = max((today - since).days + 1, 1)
    files: list[Path] = []

    for system in systems:
        sid = system["id"]
        sdir = out / sid
        sdir.mkdir(exist_ok=True)
        (sdir / "live-sample.json").write_text(json.dumps(client.live(sid), indent=2))

        day, found = since, False
        while day <= today:
            if cancelled():
                progress("Abgebrochen", None)
                return files
            path = sdir / f"{day.isoformat()}.json"
            frac = ((day - since).days + 1) / total_days
            if path.exists() and day < today - timedelta(days=1):
                files.append(path)
                found = True
                day += timedelta(days=1)
                continue
            start = datetime.combine(day, time(0), tz)
            end = datetime.combine(day + timedelta(days=1), time(0), tz)

            # Vor dem ersten Datentag monatsweise vorspulen
            if not found and day.day == 1:
                month_end = datetime.combine((day + timedelta(days=32)).replace(day=1), time(0), tz)
                if not has_values(client.historical(sid, start, month_end, "1d")):
                    progress(f"{day:%m/%Y}: keine Daten", frac)
                    day = month_end.date()
                    continue

            data = client.historical(sid, start, end, "15m")
            if has_values(data) or found:
                path.write_text(json.dumps(data))
                files.append(path)
                found = True
            if day.day == 1 or day == today:
                progress(f"{day:%m/%Y} gesichert", frac)
            day += timedelta(days=1)
    progress(f"{len(files)} Tage gesichert", 1.0)
    return files


def has_values(data) -> bool:
    for m in (data or {}).get("measurements") or []:
        for k, v in m.items():
            if k != "measuredAt" and (isinstance(v, (int, float)) and v
                                      or isinstance(v, dict) and any(v.values())):
                return True
    return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2020-01-01")
    ap.add_argument("--out", default=str(RAW_DIR))
    args = ap.parse_args()
    export_all(GridXClient(), date.fromisoformat(args.since), Path(args.out))


if __name__ == "__main__":
    main()
