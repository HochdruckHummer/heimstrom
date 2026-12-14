"""Füllt energy_15m mit simulierter Historie (nur für Demo/Tests).

    python -m heimstrom.demo_seed --days 400
"""
import argparse
import math
import random
from datetime import datetime, timedelta, timezone

from . import db
from .config import settings


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=400)
    args = ap.parse_args()
    db.migrate()
    s = settings()
    tz, kwp, cap = s.zone, s.pv_kwp or 10, (s.battery_kwh or 10) * 1000
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    end -= timedelta(minutes=end.minute % 15)
    t = end - timedelta(days=args.days)
    soc, rows, cloud = 0.5, [], 1.0
    while t < end:
        loc = t.astimezone(tz)
        h = loc.hour + loc.minute / 60
        if loc.hour == 0 and loc.minute == 0:
            cloud = random.uniform(0.2, 1.0)
        season = 0.08 + 0.92 * math.cos(math.pi * (loc.timetuple().tm_yday - 172) / 365) ** 2
        pv = kwp * 1000 * 0.75 * max(0, math.sin(math.pi * (h - 6) / 13)) * season * cloud
        house = 350 + 600 * (7 <= h < 9) + 900 * (17 <= h < 22) + random.uniform(0, 400)
        surplus = (pv - house) / 4  # Wh in 15 min
        ch = min(max(surplus, 0), (1 - soc) * cap, 1250)
        dis = min(max(-surplus, 0), (soc - 0.05) * cap, 1250) if surplus < 0 else 0
        soc += (ch - dis) / cap
        imp = max(house / 4 - pv / 4 + ch - dis, 0)
        exp = max(pv / 4 - house / 4 - ch + dis, 0)
        rows.append((t, pv / 4, house / 4, imp, exp, ch, dis, soc * 100))
        t += timedelta(minutes=15)
    db.executemany("""
        INSERT INTO energy_15m (ts, pv_wh, house_wh, grid_import_wh, grid_export_wh,
                                bat_charge_wh, bat_discharge_wh, soc_pct, source)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'demo') ON CONFLICT (ts) DO NOTHING""", rows)
    print(f"{len(rows)} Viertelstunden erzeugt")


if __name__ == "__main__":
    main()
