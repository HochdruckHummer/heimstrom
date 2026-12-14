"""Import historischer Daten über die Oberfläche."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

from . import db
from .config import settings
from .gridx import importer
from .gridx.client import GridXClient, GridXError
from .gridx.export import RAW_DIR, export_all

router = APIRouter(prefix="/api/import")


@dataclass
class Job:
    id: str
    kind: str
    state: str = "running"          # running | done | error | cancelled
    message: str = "Startet …"
    progress: float | None = 0.0
    log: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    started: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    cancel: bool = False

    def say(self, msg: str, frac: float | None = None) -> None:
        self.message = msg
        if frac is not None:
            self.progress = frac
        self.log.append(msg)
        del self.log[:-200]


JOBS: dict[str, Job] = {}
_lock = threading.Lock()


def _running() -> Job | None:
    return next((j for j in JOBS.values() if j.state == "running"), None)


class GridXRequest(BaseModel):
    username: str
    password: str
    since: date = date(2020, 1, 1)


@router.post("/gridx")
def start_gridx(req: GridXRequest):
    with _lock:
        if _running():
            raise HTTPException(409, "Es läuft bereits ein Import")
        job = Job(id=uuid.uuid4().hex[:8], kind="gridx")
        JOBS[job.id] = job

    def run():
        try:
            # Zugangsdaten nur im Speicher dieses Jobs, nirgends gespeichert
            client = GridXClient(req.username, req.password)
            job.say("Anmeldung bei gridX …")
            client.systems()
            files = export_all(client, req.since, RAW_DIR,
                               progress=lambda m, f: job.say(m, None if f is None else f * 0.9),
                               cancelled=lambda: job.cancel)
            if job.cancel:
                job.state = "cancelled"
                return
            job.say(f"Übernehme {len(files)} Tage in die Datenbank …", 0.92)
            n = importer.import_gridx_files(files)
            sample = next((f for f in reversed(files)), None)
            job.result = {"days": len(files), "quarter_hours": n,
                          "fields": importer.field_overview(json.loads(sample.read_text())) if sample else {}}
            job.say(f"Fertig: {len(files)} Tage, {n} Viertelstunden importiert", 1.0)
            job.state = "done"
        except GridXError as e:
            job.say(str(e)); job.state = "error"
        except Exception as e:  # noqa: BLE001
            job.say(f"Fehler: {e}"); job.state = "error"

    threading.Thread(target=run, daemon=True).start()
    return {"id": job.id}


@router.post("/file")
async def upload(file: UploadFile):
    content = await file.read()
    name = (file.filename or "").lower()
    try:
        if name.endswith(".zip"):
            files, n = importer.import_zip(content)
            return {"message": f"{files} gridX-Tagesdateien, {n} Viertelstunden importiert"}
        if name.endswith(".json"):
            data = json.loads(content)
            n = importer.import_gridx_day(data)
            return {"message": f"{n} Viertelstunden importiert", "fields": importer.field_overview(data)}
        if name.endswith((".csv", ".txt")):
            _, msg = importer.import_csv(content.decode("utf-8", errors="replace"))
            return {"message": msg}
    except ValueError as e:
        raise HTTPException(400, str(e))
    raise HTTPException(400, "Unterstützt: .zip / .json (gridX-Rohdaten) oder .csv")


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404)
    d = asdict(job)
    d.pop("cancel")
    return d


@router.post("/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    if job := JOBS.get(job_id):
        job.cancel = True
    return {"ok": True}


@router.post("/reimport")
def reimport():
    """Alle gesicherten gridX-Rohdaten erneut einlesen (z. B. nach Korrektur der Zuordnung)."""
    return {"quarter_hours": importer.import_gridx_dir(RAW_DIR)}


@router.get("/overview")
def overview():
    return {
        "sources": db.query("""SELECT source, min(ts) AS von, max(ts) AS bis, count(*) AS viertelstunden
                               FROM energy_15m GROUP BY source ORDER BY min(ts)"""),
        "raw_days": len(list(RAW_DIR.glob("*/????-??-??.json"))) if RAW_DIR.exists() else 0,
        "running": _running().id if _running() else None,
        "overlaps": db.query("""
            SELECT i.ts, i.duration_s, i.source, count(*) AS eigene_viertelstunden
            FROM energy_15m i JOIN energy_15m l
              ON l.source IN ('local', 'demo') AND l.source <> i.source
             AND l.ts >= i.ts AND l.ts < i.ts + make_interval(secs => i.duration_s)
            WHERE i.duration_s > 900
            GROUP BY i.ts, i.duration_s, i.source ORDER BY i.ts"""),
        "csv_help": importer.CSV_HELP,
    }


@router.delete("/source/{source}")
def delete_source(source: str):
    if source not in ("demo", "gridx", "import"):
        raise HTTPException(400, "Nur demo, gridx oder import können gelöscht werden")
    db.execute("DELETE FROM energy_15m WHERE source = %s", (source,))
    if source == "demo" and settings().driver == "demo":
        db.execute("DELETE FROM samples")
    return {"ok": True}


@router.get("/raw.zip")
def raw_zip():
    """Alle gesicherten gridX-Rohdaten als ZIP (Backup)."""
    import io
    import zipfile

    from fastapi.responses import Response

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if RAW_DIR.exists():
            for f in sorted(RAW_DIR.rglob("*.json")):
                z.write(f, f.relative_to(RAW_DIR))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="gridx-rohdaten.zip"'})
