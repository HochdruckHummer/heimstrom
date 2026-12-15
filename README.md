# Heimstrom

Selbst gehostetes Energieportal für PV-Anlagen mit Speicher – als Ersatz für
Cloud-Portale, die abgeschaltet werden (z. B. gridX/gridBox). Läuft komplett
lokal in Docker.

**Funktionen**

- Live-Energiefluss: PV, Batterie, Netz, Haushalt
- Report für Tag, Woche, Monat und Jahr: Erzeugung, Verbrauch, Netzbezug,
  Einspeisung, Batterie-Ladung und -Entladung, Direktverbrauch, Autarkie
- Kostenbilanz mit dynamischem Stromtarif (Day-Ahead-Börsenpreis plus Aufschläge)
- Jahresbericht für den Steuerberater (CSV, druckbar als PDF)
- Export und Import der gesamten gridX-Historie

## Schnellstart

```bash
cp .env.example .env        # Werte anpassen
docker compose up -d --build
```

Danach ist das Portal unter http://localhost:8080 erreichbar.

Ausprobieren ohne Anlage: `DRIVER=demo` und simulierte Historie erzeugen:

```bash
docker compose run --rm collector python -m heimstrom.demo_seed --days 400
```

## Betrieb mit Portainer (empfohlen)

Voraussetzung: Linux-Docker-Host (Ubuntu, NAS mit Docker) im selben Netz wie
der Wechselrichter. Die Images werden per GitHub Action für `amd64` und `arm64`
gebaut (`.github/workflows/images.yml`) und öffentlich in der GitHub Container
Registry bereitgestellt (`ghcr.io/hochdruckhummer/heimstrom`,
`ghcr.io/hochdruckhummer/heimstrom-eebus`). Ein Registry-Login ist nicht nötig.

1. Portainer → **Stacks → Add stack**
2. Inhalt von [`docker-compose.portainer.yml`](docker-compose.portainer.yml) in den
   Web-Editor kopieren (oder *Repository* mit diesem Git-Repo und Compose-Pfad
   `docker-compose.portainer.yml`).
3. Unter **Environment variables** mindestens setzen:

   | Variable | Beispiel |
   |---|---|
   | `POSTGRES_PASSWORD` | ein sicheres Passwort |
   | `DATA_PATH` | `/opt/heimstrom/data` (Synology: `/volume1/docker/heimstrom`) |

   Optional: `WEB_PORT` (Standard 8080), `TZ` (Standard `Europe/Berlin`),
   `IMAGE_TAG` (Standard `latest`, oder eine feste Version), `IMAGE_REPO`
   (nur für eigene Forks).
4. **Deploy the stack**, dann `http://<host>:8080` öffnen.
5. **Mehr → Anlage** und **Mehr → Stromtarif** ausfüllen. Tarife haben ein
   Gültig-ab-Datum, Preisänderungen werden also als neuer Tarif angelegt und
   alte Zeiträume bleiben richtig berechnet.
6. **Mehr → Wechselrichter (EEBUS)**: Gerät auswählen und die Kopplung am
   Wechselrichter bestätigen (siehe unten).

### Variante: Weboberfläche mit eigener IP (macvlan)

Statt `docker-compose.portainer.yml` die Datei
[`docker-compose.portainer-macvlan.yml`](docker-compose.portainer-macvlan.yml)
als Compose-Pfad nehmen. Zusätzliche Variablen:

| Variable | Beispiel |
|---|---|
| `MACVLAN_NETWORK` | Name des vorhandenen macvlan-Netzes, z. B. `macvlan2` |
| `WEB_IP` | `192.168.14.42` |
| `WEB_MAC` | `02:42:c0:a8:0e:2a` |

Die Oberfläche ist dann unter `http://<WEB_IP>/` erreichbar. Voraussetzung:
Docker Engine 28 / Compose 2.33 oder neuer. Der EEBUS-Dienst läuft weiterhin
im Host-Netzwerk; der Docker-Host muss daher im selben Netz wie der
Wechselrichter liegen oder mDNS muss zwischen den Netzen weitergeleitet werden.

In `DATA_PATH` liegen das EEBUS-Zertifikat (die Identität von Heimstrom
gegenüber dem Wechselrichter) und die gridX-Rohdaten. Messwerte, Tarife und
Einstellungen liegen in der Datenbank (Docker-Volume `dbdata`). Beides ins
Backup aufnehmen, für die Datenbank z. B.:

```bash
docker exec <stack>-db-1 pg_dump -U heimstrom heimstrom | gzip > heimstrom-$(date +%F).sql.gz
```

## Historische Daten importieren

In der Oberfläche unter **Mehr → Historie aus gridX übernehmen**: E-Mail und
Passwort des E.ON-Home-Zugangs eingeben, Startdatum wählen, fertig. Die
Rohdaten landen in `./data/gridx-raw/` (**zusätzlich sichern**), die
Zugangsdaten werden nicht gespeichert. Ein erneuter Abruf lädt nur fehlende Tage.

Unter **Mehr → Datei importieren** lassen sich gridX-Rohdaten (`.zip`/`.json`)
oder beliebige Daten als CSV einspielen (Format siehe dort).

Alternativ per Kommandozeile:

1. `GRIDX_USERNAME` und `GRIDX_PASSWORD` in `.env` eintragen.
2. Rohdaten herunterladen. Das Skript kann beliebig oft erneut laufen:
   ```bash
   docker compose run --rm collector python -m heimstrom.gridx.export --since 2020-01-01
   ```
   Die Dateien landen in `./data/gridx-raw/`. **Diesen Ordner zusätzlich sichern.**
3. In die Datenbank übernehmen:
   ```bash
   docker compose run --rm collector python -m heimstrom.gridx.importer
   ```

## Datenquellen (Treiber)

| `DRIVER`      | Quelle                                 | Status        |
|---------------|----------------------------------------|---------------|
| `demo`        | Simulation                             | fertig        |
| `gridx_cloud` | gridX-Cloud-API                        | bis Abschaltung |
| `eebus`       | lokal über EEBUS (z. B. Vitocharge VX3) | in Erprobung |

### EEBUS (rein lokal)

Der Dienst `eebus-bridge` (Go, [eebus-go](https://github.com/enbility/eebus-go))
meldet sich im Heimnetz als Energiemanager und liest PV (VAPD), Batterie (VABD)
und, falls angeboten, den Netzanschlusspunkt (MGCP).

1. Mit dem Portainer-Stack läuft der Dienst automatisch (`DRIVER=eebus`).
   Lokal: `DRIVER=eebus` in `.env`, dann `docker compose --profile eebus up -d`
   (nur unter Linux, braucht Host-Netzwerk).
2. In der Oberfläche unter **Mehr → Wechselrichter (EEBUS)** das gefundene
   Gerät mit **Verbinden** auswählen. Die Wahl wird gespeichert.
   (Alternativ: `EEBUS_REMOTE_SKI` setzen.)
3. Kopplung am Gerät bestätigen. Beim Vitocharge VX3 in der ViGuide-App:
   *Externes EMS* → „Heimstrom-EMS“ auswählen. Achtung: Ein bereits gekoppeltes
   EMS (z. B. gridBox) wird dabei ersetzt.

Status und Rohwerte: `http://<host>:8090/state`

Neue Treiber implementieren `heimstrom.drivers.Driver.read()`.

## Datenmodell

- `samples`: Momentaufnahmen in W (`grid_w` > 0 = Bezug, `battery_w` > 0 = Entladung)
- `energy_15m`: Energie je Viertelstunde in Wh, die Grundlage aller Auswertungen
- `spot_prices`: Day-Ahead-Preise (Quelle: Energy-Charts / Bundesnetzagentur | SMARD.de, CC BY 4.0)

## Hinweis

Kein offizielles Produkt von Viessmann, E.ON oder gridX. Markennamen dienen nur
der Beschreibung der Kompatibilität. Der Steuerbericht ersetzt keine Steuerberatung.

## Lizenz

[MIT](LICENSE). Verwendet [eebus-go](https://github.com/enbility/eebus-go) (MIT)
und [Chart.js](https://www.chartjs.org/) (MIT).
