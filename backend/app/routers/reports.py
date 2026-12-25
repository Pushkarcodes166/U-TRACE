"""Report generation and download."""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import REPORT_DIR
from ..db import get_db
from ..schemas import ReportRequest
from ..services import reporting

router = APIRouter(prefix="/api/reports", tags=["Reports"])


@router.get("")
def list_reports(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT id, report_ref, report_type, parcel_id, aoi_id, file_format, file_size,
               content_summary, generated_by, created_at, file_path
          FROM property_monitor.generated_reports ORDER BY id DESC LIMIT 100""")).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d.pop("file_path", None)
        d["created_at"] = d["created_at"].isoformat()
        out.append(d)
    return {"reports": out, "count": len(out)}


@router.post("/generate", status_code=201)
def generate(payload: ReportRequest, db: Session = Depends(get_db)):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")

    if payload.report_type == "parcel":
        if not payload.parcel_id:
            raise HTTPException(400, "parcel_id is required for a parcel report")
        exists = db.execute(text("SELECT 1 FROM property_monitor.land_parcels WHERE id=:i"),
                            {"i": payload.parcel_id}).scalar()
        if not exists:
            raise HTTPException(404, f"parcel {payload.parcel_id} not found")
        if payload.file_format == "pdf":
            path = REPORT_DIR / f"parcel_{payload.parcel_id}_{stamp}.pdf"
            try:
                summary = reporting.parcel_report_pdf(db, payload.parcel_id, path,
                                                       payload.generated_by)
            except Exception as exc:
                raise HTTPException(500, f"PDF generation failed: {exc}")
        else:
            path = REPORT_DIR / f"parcels_{stamp}.csv"
            summary = reporting.parcels_csv(db, path)
        ref = summary.pop("report_ref", f"RPT-PARCEL-{payload.parcel_id}-{stamp}")
        report_type = "parcel"
    elif payload.report_type == "aoi":
        path = REPORT_DIR / f"aoi_{payload.aoi_id or 'all'}_{stamp}.csv"
        summary = reporting.discrepancies_csv(db, path)
        ref = f"RPT-AOI-{payload.aoi_id or 'all'}-{stamp}"
        report_type = "aoi"
    else:
        path = REPORT_DIR / f"discrepancies_{stamp}.csv"
        summary = reporting.discrepancies_csv(db, path)
        ref = f"RPT-SYSTEM-{stamp}"
        report_type = "system"

    size = path.stat().st_size if path.exists() else 0
    rid = db.execute(text("""
        INSERT INTO property_monitor.generated_reports
          (report_ref, report_type, parcel_id, aoi_id, file_format, file_path, file_size,
           content_summary, generated_by)
        VALUES (:r,:t,:p,:a,:f,:fp,:fs,CAST(:cs AS jsonb),:g) RETURNING id"""),
        {"r": ref, "t": report_type, "p": payload.parcel_id, "a": payload.aoi_id,
         "f": payload.file_format, "fp": str(path), "fs": size,
         "cs": json.dumps(summary, default=str), "g": payload.generated_by}).scalar()
    db.commit()
    return {"id": int(rid), "report_ref": ref, "file_format": payload.file_format,
            "file_size": size, "summary": summary,
            "download_url": f"/api/reports/{int(rid)}/download"}


@router.get("/{report_id}")
def report_detail(report_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("SELECT * FROM property_monitor.generated_reports WHERE id=:i"),
                   {"i": report_id}).first()
    if not r:
        raise HTTPException(404, f"report {report_id} not found")
    d = dict(r._mapping)
    d["created_at"] = d["created_at"].isoformat()
    d["download_url"] = f"/api/reports/{report_id}/download"
    return d


@router.get("/{report_id}/download")
def download(report_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""SELECT file_path, file_format, report_ref
                             FROM property_monitor.generated_reports WHERE id=:i"""),
                   {"i": report_id}).first()
    if not r:
        raise HTTPException(404, f"report {report_id} not found")
    from pathlib import Path

    p = Path(r.file_path)
    if not p.exists():
        raise HTTPException(410, f"report file is missing on disk: {p.name}")
    media = "application/pdf" if r.file_format == "pdf" else "text/csv"
    return FileResponse(str(p), media_type=media, filename=p.name)
