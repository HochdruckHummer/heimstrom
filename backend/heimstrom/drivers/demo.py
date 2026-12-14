"""Simulierte Anlage zum Ausprobieren ohne Hardware."""
import math
import random
from datetime import datetime, timezone

from ..config import settings
from . import Driver, Sample


class DemoDriver(Driver):
    name = "demo"

    def __init__(self):
        s = settings()
        self.kwp = s.pv_kwp or 10
        self.cap_wh = (s.battery_kwh or 10) * 1000
        self.soc = 0.5
        self.last = None

    def read(self) -> Sample:
        now = datetime.now(timezone.utc)
        local = now.astimezone(settings().zone)
        h = local.hour + local.minute / 60
        season = 0.08 + 0.92 * math.cos(math.pi * (local.timetuple().tm_yday - 172) / 365) ** 2
        sun = max(0.0, math.sin(math.pi * (h - 6) / 13))
        pv = self.kwp * 1000 * 0.75 * sun * season * random.uniform(0.8, 1.0)
        house = 350 + 600 * (7 <= h < 9) + 900 * (17 <= h < 22) + random.uniform(-80, 400)

        surplus = pv - house
        dt_h = 0 if self.last is None else (now - self.last).total_seconds() / 3600
        self.last = now
        bat = 0.0
        if surplus > 0 and self.soc < 1:
            bat = -min(surplus, 5000)
        elif surplus < 0 and self.soc > 0.05:
            bat = min(-surplus, 5000)
        self.soc = min(1, max(0, self.soc - bat * dt_h / self.cap_wh))
        grid = house - pv - bat
        return Sample(ts=now, pv_w=pv, grid_w=grid, battery_w=bat,
                      house_w=house, soc_pct=self.soc * 100)
