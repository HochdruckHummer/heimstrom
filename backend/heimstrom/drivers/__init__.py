"""Treiber liefern Momentaufnahmen der Anlage.

Ein neuer Treiber implementiert `Driver.read()` und wird in `REGISTRY`
eingetragen. Vorzeichen-Konvention siehe `Sample`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Sample:
    ts: datetime
    pv_w: float | None = None          # PV-Erzeugung gesamt
    grid_w: float | None = None        # >0 Netzbezug, <0 Einspeisung
    battery_w: float | None = None     # >0 Entladung, <0 Ladung
    house_w: float | None = None       # Hausverbrauch
    soc_pct: float | None = None       # Ladezustand 0..100
    # Fortlaufende Zählerstände in Wh (optional, für das Nachtragen von Ausfällen)
    pv_total_wh: float | None = None
    grid_import_total_wh: float | None = None
    grid_export_total_wh: float | None = None
    bat_charge_total_wh: float | None = None
    bat_discharge_total_wh: float | None = None
    extra: dict = field(default_factory=dict)

    def complete(self) -> "Sample":
        """Fehlenden Hausverbrauch aus der Energiebilanz ableiten."""
        if self.house_w is None and None not in (self.pv_w, self.grid_w):
            self.house_w = self.pv_w + self.grid_w + (self.battery_w or 0)
        return self


class NoData(RuntimeError):
    """Der Treiber hat gerade keine gültigen Werte (z. B. Gerät nicht verbunden).
    Es wird dann keine Momentaufnahme gespeichert; die Lücke wird später,
    soweit möglich, aus Zählerständen nachgetragen."""


class Driver:
    name = "base"

    def read(self) -> Sample:
        raise NotImplementedError


def load(name: str) -> Driver:
    if name == "demo":
        from .demo import DemoDriver
        return DemoDriver()
    if name == "gridx_cloud":
        from .gridx_cloud import GridXCloudDriver
        return GridXCloudDriver()
    if name == "eebus":
        from .eebus import EebusDriver
        return EebusDriver()
    raise ValueError(f"Unbekannter Treiber: {name}")
