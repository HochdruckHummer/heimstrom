-- Leistungs-Momentaufnahmen (W). Vorzeichen:
--   grid_w    > 0 Netzbezug,      < 0 Einspeisung
--   battery_w > 0 Entladung,      < 0 Ladung
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS samples (
    ts         timestamptz NOT NULL,
    pv_w       double precision,
    grid_w     double precision,
    battery_w  double precision,
    house_w    double precision,
    soc_pct    double precision,
    extra      jsonb,
    PRIMARY KEY (ts)
);
SELECT create_hypertable('samples', 'ts', if_not_exists => TRUE);

-- Energie je 15-Minuten-Intervall (Wh). Grundlage aller Auswertungen.
CREATE TABLE IF NOT EXISTS energy_15m (
    ts                 timestamptz PRIMARY KEY,   -- Intervallbeginn
    pv_wh              double precision NOT NULL DEFAULT 0,
    house_wh           double precision NOT NULL DEFAULT 0,
    grid_import_wh     double precision NOT NULL DEFAULT 0,
    grid_export_wh     double precision NOT NULL DEFAULT 0,
    bat_charge_wh      double precision NOT NULL DEFAULT 0,
    bat_discharge_wh   double precision NOT NULL DEFAULT 0,
    soc_pct            double precision,
    source             text NOT NULL             -- local | gridx | demo
);

-- Börsenpreise (Day-Ahead) in ct/kWh netto, 15-Minuten-Raster
CREATE TABLE IF NOT EXISTS spot_prices (
    ts       timestamptz PRIMARY KEY,
    ct_net   double precision NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key    text PRIMARY KEY,
    value  jsonb NOT NULL
);
ALTER TABLE energy_15m ADD COLUMN IF NOT EXISTS duration_s integer NOT NULL DEFAULT 900;  -- abgedeckter Zeitraum (15 min, Tag, Monat …)

-- Zählerstände des Geräts (Wh, fortlaufend). Damit lassen sich Ausfallzeiten
-- nachträglich als Summe rekonstruieren.
ALTER TABLE samples ADD COLUMN IF NOT EXISTS pv_total_wh double precision;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS grid_import_total_wh double precision;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS grid_export_total_wh double precision;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS bat_charge_total_wh double precision;
ALTER TABLE samples ADD COLUMN IF NOT EXISTS bat_discharge_total_wh double precision;
-- Vermerk, z. B. bei nachgetragenen Ausfallzeiten
ALTER TABLE energy_15m ADD COLUMN IF NOT EXISTS note text;

-- Tarife mit Gültigkeitsbeginn. Der früheste Tarif gilt auch für alle Zeiten davor.
CREATE TABLE IF NOT EXISTS tariffs (
    valid_from    date PRIMARY KEY,
    mode          text NOT NULL DEFAULT 'fixed' CHECK (mode IN ('fixed', 'dynamic')),
    import_ct     double precision NOT NULL,   -- Bezugspreis brutto (bei dynamic: Ersatzwert ohne Börsenpreis)
    surcharge_ct  double precision NOT NULL DEFAULT 0,   -- nur dynamic: Aufschlag brutto
    vat           double precision NOT NULL DEFAULT 0.19, -- nur dynamic: MwSt auf den Börsenpreis
    feed_in_ct    double precision NOT NULL    -- Einspeisevergütung
);
