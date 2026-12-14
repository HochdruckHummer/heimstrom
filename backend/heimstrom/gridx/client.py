"""Minimaler Client für die gridX-Cloud (api.gridx.de).

Login per Auth0 "password-realm"-Grant, danach Bearer-Token.
Endpunkte: /systems, /systems/{id}/live, /systems/{id}/historical
"""
from __future__ import annotations

import time
from datetime import datetime

import httpx

from ..config import settings

TOKEN_URL = "https://gridx.eu.auth0.com/oauth/token"
API = "https://api.gridx.de"


class GridXError(RuntimeError):
    pass


class GridXClient:
    def __init__(self, username: str | None = None, password: str | None = None):
        s = settings()
        self.username = username or s.gridx_username
        self.password = password or s.gridx_password
        if not self.username or not self.password:
            raise GridXError("GRIDX_USERNAME und GRIDX_PASSWORD fehlen in der .env")
        self.realm = s.gridx_realm
        self.client_id = s.gridx_client_id
        self._token: str | None = None
        self._expires = 0.0
        self.http = httpx.Client(timeout=60)

    def _login(self) -> None:
        r = self.http.post(
            TOKEN_URL,
            data={
                "grant_type": "http://auth0.com/oauth/grant-type/password-realm",
                "username": self.username,
                "password": self.password,
                "audience": "https://api.gridx.de",
                "realm": self.realm,
                "scope": "email openid offline_access",
                "client_id": self.client_id,
            },
        )
        if r.status_code in (401, 403):
            raise GridXError(f"Login abgelehnt: {r.text[:200]}")
        r.raise_for_status()
        body = r.json()
        self._token = body.get("access_token") or body.get("id_token")
        self._expires = time.time() + float(body.get("expires_in", 3600)) - 60

    def _get(self, path: str, params: dict | None = None):
        if not self._token or time.time() > self._expires:
            self._login()
        for attempt in range(5):
            r = self.http.get(API + path, params=params,
                              headers={"Authorization": f"Bearer {self._token}"})
            if r.status_code == 401:
                self._login()
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        raise GridXError(f"{path}: wiederholt fehlgeschlagen ({r.status_code})")

    def systems(self) -> list[dict]:
        return self._get("/systems")

    def live(self, system_id: str) -> dict:
        return self._get(f"/systems/{system_id}/live")

    def historical(self, system_id: str, start: datetime, end: datetime,
                   resolution: str = "15m") -> dict:
        return self._get(
            f"/systems/{system_id}/historical",
            {"interval": f"{start.isoformat()}/{end.isoformat()}",
             "resolution": resolution},
        )
