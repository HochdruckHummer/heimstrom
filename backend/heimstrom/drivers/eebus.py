"""Lokale Daten über den eebus-bridge-Dienst (EEBUS, z. B. Vitocharge VX3).

Use Cases: VAPD (PV), VABD (Batterie), MGCP (Netzanschlusspunkt).
Leistungswerte älter als 60 s gelten als nicht vorhanden. Zählerstände
dürfen älter sein (manche Geräte melden sie nur alle paar Minuten).
"""
from datetime import datetime, timedelta, timezone

import httpx

from ..config import settings
from . import Driver, NoData, Sample

MAX_AGE_POWER = timedelta(seconds=60)
MAX_AGE_COUNTER = timedelta(minutes=15)


class EebusDriver(Driver):
    name = "eebus"

    def __init__(self):
        self.url = settings().eebus_bridge_url.rstrip("/") + "/state"
        self.http = httpx.Client(timeout=5)

    def read(self) -> Sample:
        try:
            state = self.http.get(self.url).json()
        except httpx.HTTPError as e:
            raise NoData(f"EEBUS-Dienst nicht erreichbar: {e}") from e
        now = datetime.now(timezone.utc)
        vals = state.get("values") or {}

        def v(name, max_age=MAX_AGE_POWER, absolute=False):
            x = vals.get(name)
            if not x:
                return None
            ts = datetime.fromisoformat(x["ts"].replace("Z", "+00:00"))
            if now - ts > max_age:
                return None
            return abs(x["v"]) if absolute else x["v"]

        pv, grid, bat = v("pv_power_w"), v("grid_power_w"), v("battery_power_w")
        if not state.get("connected") or (pv is None and grid is None and bat is None):
            raise NoData("Keine aktuellen Werte vom Wechselrichter")

        c = MAX_AGE_COUNTER
        return Sample(
            ts=now,
            pv_w=pv,
            grid_w=grid,                          # EEBUS: + Bezug, - Einspeisung
            battery_w=-bat if bat is not None else None,   # EEBUS: + Ladung
            soc_pct=v("battery_soc_pct"),
            pv_total_wh=v("pv_yield_wh", c),
            grid_import_total_wh=v("grid_consumed_wh", c, True),
            grid_export_total_wh=v("grid_feedin_wh", c, True),
            bat_charge_total_wh=v("battery_charged_wh", c),
            bat_discharge_total_wh=v("battery_discharged_wh", c),
        )
