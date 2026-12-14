"""Weiterleitung zum eebus-bridge-Dienst für die Oberfläche."""
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import settings

router = APIRouter(prefix="/api/eebus")


def _url(path: str) -> str:
    return settings().eebus_bridge_url.rstrip("/") + path


@router.get("")
def state():
    try:
        return {"reachable": True, **httpx.get(_url("/state"), timeout=4).json()}
    except httpx.HTTPError as e:
        return {"reachable": False, "error": str(e), "url": settings().eebus_bridge_url}


class Remote(BaseModel):
    ski: str


@router.post("/remote")
def set_remote(req: Remote):
    try:
        r = httpx.post(_url("/remote"), json={"ski": req.ski}, timeout=6)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"EEBUS-Dienst nicht erreichbar: {e}")
    if r.status_code != 200:
        raise HTTPException(400, r.text.strip())
    return r.json()
