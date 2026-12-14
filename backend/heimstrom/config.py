from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://heimstrom:heimstrom@localhost:5432/heimstrom"
    tz: str = "Europe/Berlin"

    driver: str = "demo"
    poll_seconds: float = 10
    eebus_bridge_url: str = "http://host.docker.internal:8090"

    gridx_username: str = ""
    gridx_password: str = ""
    gridx_realm: str = "eon-home-authentication-db"
    gridx_client_id: str = "mG0Phmo7DmnvAqO7p6B0WOYBODppY3cc"

    # Nur noch Vorbelegung beim allerersten Start; danach gilt die Oberfläche.
    price_mode: str = "fixed"
    price_bidding_zone: str = "DE-LU"
    price_vat: float = 0.19
    price_surcharge_ct_gross: float = 15.55
    price_fixed_ct_gross: float = 35.0
    feed_in_ct: float = 7.0

    system_name: str = "Meine PV-Anlage"
    pv_kwp: float = 0
    battery_kwh: float = 0

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)


@lru_cache
def settings() -> Settings:
    return Settings()
