# Heimstrom – lokaler Ersatz für Viessmann gridBox, gridX und E.ON Home

**Ihr PV-Portal gehört Ihnen.** Heimstrom ist ein selbst gehostetes
Energieportal für PV-Anlagen mit Batteriespeicher. Es liest die Daten direkt
im Heimnetz vom Wechselrichter (EEBUS) und läuft komplett lokal in Docker:
ohne Cloud, ohne Herstellerkonto, ohne gridBox.

Entstanden ist es, weil die gridX-Plattform hinter dem Portal **E.ON Home**
(eon.gridx.de) abgeschaltet wird, über die Viessmann-Anlagen mit **gridBox**
ihre Daten anzeigen. Wer sich darauf verlassen hat, steht ohne Auswertungen
da. Heimstrom ist der Nachfolger mit dem gewohnten Funktionsumfang und macht
die gridBox überflüssig. Es funktioniert weiter, egal ob ein Hersteller oder
Dienstleister sein Portal einstellt, Preise ändert oder Daten sperrt.

- **Lokal:** Daten bleiben im eigenen Netz, die Oberfläche läuft auf dem eigenen Server (NAS, Ubuntu, Portainer)
- **Unabhängig:** kein Cloud-Konto, kein Abo, keine Abschaltung durch Dritte
- **Vollständig:** die bisherige Historie aus gridX lässt sich importieren
- **Offen:** MIT-Lizenz, Docker-Images für amd64 und arm64

Entwickelt und getestet mit einer **Viessmann Vitocharge VX3** (PV-Wechselrichter
mit Batteriespeicher). Andere Geräte mit EEBUS-Unterstützung
(Anwendungsfälle VAPD, VABD, MGCP) sollten ebenfalls funktionieren.

> **Stand 0.1:** Gerätesuche und Verbindungsaufbau zur Vitocharge sind getestet,
> die laufende Datenübertragung per EEBUS noch nicht. Rückmeldungen mit
> anderen Anlagen sind willkommen.

## Funktionen

Wie im gridX-/E.ON-Home-Portal:

- **Live-Energiefluss:** PV, Batterie (mit Ladezustand), Netz, Haushalt
- **Reports für Tag, Woche, Monat und Jahr:** Erzeugung, Verbrauch, Netzbezug,
  Einspeisung, Batterieladung und -entladung, Direktverbrauch, Autarkie,
  Eigenverbrauchsquote
- **Kostenbilanz:** Stromkosten, Ersparnis durch PV, Einspeisevergütung,
  durchschnittlicher Strompreis mit und ohne PV
- **Stromtarife mit Gültig-ab-Datum:** Festpreis oder dynamisch
  (Day-Ahead-Börsenpreis plus Aufschläge), Preisänderungen bleiben historisch richtig

Zusätzlich:

- **Jahresbericht für den Steuerberater:** Monatswerte für Erzeugung,
  Eigenverbrauch, Einspeisung und Netzbezug, als CSV oder druckbar als PDF
- **gridX-Historie übernehmen:** direkt aus der gridX-Cloud abrufen (solange sie
  läuft) oder den CSV-Export aus dem Portal hochladen
- **Ausfallsicher:** War der Server z. B. eine Woche aus, werden die Werte aus
  den Zählerständen des Wechselrichters nachgetragen
- **Mobil nutzbar:** Oberfläche für Smartphone und Desktop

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
