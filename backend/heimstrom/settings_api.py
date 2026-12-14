"""Einstellungen aus der Oberfläche: Anlagendaten und Tarife."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import store

router = APIRouter(prefix="/api/settings")


class System(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    pv_kwp: float = Field(ge=0, le=1000)
    battery_kwh: float = Field(ge=0, le=1000)
    bidding_zone: str = Field(default="DE-LU", max_length=20)


class Tariff(BaseModel):
    valid_from: date
    mode: Literal["fixed", "dynamic"] = "fixed"
    import_ct: float = Field(ge=0, le=500)
    surcharge_ct: float = Field(default=0, ge=-100, le=500)
    vat: float = Field(default=0.19, ge=0, le=1)
    feed_in_ct: float = Field(ge=0, le=200)


@router.get("")
def get_settings():
    return {"system": store.system(), "tariffs": store.tariffs()}


@router.put("/system")
def put_system(s: System):
    return store.set_system(s.model_dump())


@router.put("/tariffs")
def put_tariff(t: Tariff, replace: date | None = None):
    """Legt einen Tarif an oder ändert ihn. `replace`: bisheriges Gültig-ab-Datum,
    falls das Datum geändert wurde."""
    store.save_tariff(t.model_dump())
    if replace and replace != t.valid_from:
        store.delete_tariff(replace)
    return store.tariffs()


@router.delete("/tariffs/{valid_from}")
def delete_tariff(valid_from: date):
    try:
        store.delete_tariff(valid_from)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return store.tariffs()
