"""Lokale Daten über den eebus-bridge-Dienst (EEBUS, z. B. Vitocharge VX3).

Use Cases: VAPD (PV), VABD (Batterie), MGCP (Netzanschlusspunkt).
Werte, die älter als 60 s sind, gelten als nicht vorhanden.
"""
from datetime import datetime, timedelta, timezone

import httpx

from ..config import settings
from . import Driver, Sample

MAX_AGE = timedelta(seconds=60)


class EebusDriver(Driver):
    name = "eebus"

    def __init__(self):
        self.url = settings().eebus_bridge_url.rstrip("/") + "/state"
        self.http = httpx.Client(timeout=5)

    def read(self) -> Sample:
        state = self.http.get(self.url).json()
        now = datetime.now(timezone.utc)
        vals = state.get("values") or {}

        def v(name):
            x = vals.get(name)
            if not x:
                return None
            ts = datetime.fromisoformat(x["ts"].replace("Z", "+00:00"))
            return x["v"] if now - ts < MAX_AGE else None

        bat = v("battery_power_w")             # EEBUS: + Ladung, - Entladung
        return Sample(
            ts=now,
            pv_w=v("pv_power_w"),
            grid_w=v("grid_power_w"),          # EEBUS: + Bezug, - Einspeisung
            battery_w=-bat if bat is not None else None,
            soc_pct=v("battery_soc_pct"),
            extra={"counters": {k: x["v"] for k, x in vals.items() if k.endswith("_wh")},
                   "connected": state.get("connected")},
        )
