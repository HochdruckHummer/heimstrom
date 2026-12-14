"""Live-Daten aus der gridX-Cloud. Läuft nur, solange die Cloud existiert.

Die Rohantwort wird in `extra` mitgespeichert, damit die Feldzuordnung
später anhand echter Daten überprüft werden kann.
"""
from datetime import datetime, timezone

from ..gridx.client import GridXClient
from . import Driver, Sample


def _f(d, path):
    for p in path.split("."):
        d = d.get(p) if isinstance(d, dict) else None
    return float(d) if isinstance(d, (int, float)) else None


class GridXCloudDriver(Driver):
    name = "gridx_cloud"

    def __init__(self):
        self.client = GridXClient()
        self.system_id = self.client.systems()[0]["id"]

    def read(self) -> Sample:
        raw = self.client.live(self.system_id)
        soc = _f(raw, "battery.stateOfCharge")
        if soc is not None and soc <= 1:
            soc *= 100
        ts = raw.get("measuredAt")
        return Sample(
            ts=datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else datetime.now(timezone.utc),
            pv_w=_f(raw, "photovoltaic") if _f(raw, "photovoltaic") is not None else _f(raw, "production"),
            grid_w=_f(raw, "grid"),
            battery_w=_f(raw, "battery.power"),
            house_w=_f(raw, "totalConsumption") or _f(raw, "consumption"),
            soc_pct=soc,
            extra=raw,
        ).complete()
