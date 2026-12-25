"""Evidence management and the human verification workflow."""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import EvidenceCreate, VerificationCreate

router = APIRouter(prefix="/api", tags=["Evidence & Verification"])

VALID_STATUS = {"pending_review", "potential_discrepancy", "verified_overlap",
                "no_detected_overlap", "insufficient_data", "rejected"}


# ---------------------------------------------------------------------------
# evidence
# ---------------------------------------------------------------------------
@router.post("/evidence", status_code=201)
def create_evidence(payload: EvidenceCreate, db: Session = Depends(get_db)):
    geom_sql = ("ST_GeomFromText(:gwkt,4326)" if payload.geometry else "NULL")
    gwkt = None
    if payload.geometry:
        from ..services.geo import geojson_to_geom

        try:
            gwkt = geojson_to_geom(payload.geometry).wkt
        except Exception as exc:
            raise HTTPException(400, f"invalid evidence geometry: {exc}")
    for label, tbl, val in (("parcel", "land_parcels", payload.parcel_id),
                            ("change region", "change_regions", payload.change_region_id),
                            ("discrepancy", "discrepancy_results", payload.discrepancy_id),
                            ("observation", "satellite_observations", payload.observation_id)):
        if val and not db.execute(text(f"SELECT 1 FROM property_monitor.{tbl} WHERE id=:i"),
                                  {"i": val}).scalar():
            raise HTTPException(404, f"{label} {val} not found")
    eid = db.execute(text(f"""
        INSERT INTO property_monitor.evidence
          (evidence_type, title, description, parcel_id, change_region_id, discrepancy_id,
           observation_id, source_key, quality_weight, payload, geom, created_by)
        VALUES (:t,:ti,:d,:p,:cr,:di,:ob,:sk,:qw,CAST(:pl AS jsonb),{geom_sql},:cb)
        RETURNING id"""),
        {"t": payload.evidence_type, "ti": payload.title, "d": payload.description,
         "p": payload.parcel_id, "cr": payload.change_region_id, "di": payload.discrepancy_id,
         "ob": payload.observation_id, "sk": payload.source_key,
         "qw": payload.quality_weight, "pl": json.dumps(payload.payload),
         "gwkt": gwkt, "cb": payload.created_by}).scalar()
    db.commit()
    return {"id": int(eid), "status": "created"}


@router.get("/evidence")
def list_evidence(parcel_id: int | None = None, discrepancy_id: int | None = None,
                  change_region_id: int | None = None, evidence_type: str | None = None,
                  db: Session = Depends(get_db)):
    clauses, params = [], {}
    for k, v in (("parcel_id", parcel_id), ("discrepancy_id", discrepancy_id),
                 ("change_region_id", change_region_id), ("evidence_type", evidence_type)):
        if v is not None:
            clauses.append(f"e.{k}=:{k}"); params[k] = v
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(text(f"""
        SELECT e.id, e.evidence_type, e.title, e.description, e.parcel_id, e.change_region_id,
               e.discrepancy_id, e.observation_id, e.source_key, e.quality_weight,
               e.created_by, e.created_at, e.payload,
               CASE WHEN e.geom IS NULL THEN NULL ELSE ST_AsGeoJSON(e.geom) END AS gj
          FROM property_monitor.evidence e {where} ORDER BY e.id DESC LIMIT 300"""), params).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["geometry"] = json.loads(d.pop("gj")) if d["gj"] else None
        d.pop("gj", None)
        d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
        out.append(d)
    return {"evidence": out, "count": len(out)}


@router.get("/evidence/{evidence_id}")
def evidence_detail(evidence_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT e.*, CASE WHEN e.geom IS NULL THEN NULL ELSE ST_AsGeoJSON(e.geom) END AS gj
          FROM property_monitor.evidence e WHERE e.id=:i"""), {"i": evidence_id}).first()
    if not r:
        raise HTTPException(404, f"evidence {evidence_id} not found")
    d = dict(r._mapping)
    d["geometry"] = json.loads(d.pop("gj")) if d["gj"] else None
    d.pop("geom", None)
    d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
    return d


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------
_TARGET = {
    "discrepancy": ("discrepancy_results", "status"),
    "change_region": ("change_regions", "status"),
    "parcel": ("land_parcels", "verification_status"),
}

_DECISION_TO_STATUS = {
    "pending_review": "pending_review",
    "verified_overlap": "verified_overlap",
    "rejected": "rejected",
    "insufficient_data": "insufficient_data",
    "request_investigation": "pending_review",
}


@router.post("/verification", status_code=201)
def verify(payload: VerificationCreate, db: Session = Depends(get_db)):
    table, status_col = _TARGET[payload.entity_type]
    cur = db.execute(text(f"SELECT {status_col} FROM property_monitor.{table} WHERE id=:i"),
                     {"i": payload.entity_id}).scalar()
    if cur is None and not db.execute(text(f"SELECT 1 FROM property_monitor.{table} WHERE id=:i"),
                                      {"i": payload.entity_id}).scalar():
        raise HTTPException(404, f"{payload.entity_type} {payload.entity_id} not found")
    new_status = _DECISION_TO_STATUS[payload.decision]
    if new_status not in VALID_STATUS:
        raise HTTPException(400, f"unsupported target status {new_status}")

    db.execute(text(f"UPDATE property_monitor.{table} SET {status_col}=:s WHERE id=:i"),
               {"s": new_status, "i": payload.entity_id})

    vid = db.execute(text("""
        INSERT INTO property_monitor.verification_history
          (entity_type, entity_id, previous_status, new_status, decision, reviewer, notes)
        VALUES (:et,:ei,:pv,:nv,:dd,:rv,:nt) RETURNING id"""),
        {"et": payload.entity_type, "ei": payload.entity_id, "pv": cur, "nv": new_status,
         "dd": payload.decision, "rv": payload.reviewer, "nt": payload.notes}).scalar()

    if payload.entity_type == "change_region":
        db.execute(text("""INSERT INTO property_monitor.region_history
                             (change_region_id, event_type, detail, actor)
                           VALUES (:r,'status_change',CAST(:d AS jsonb),:a)"""),
                   {"r": payload.entity_id,
                    "d": json.dumps({"from": cur, "to": new_status, "decision": payload.decision,
                                     "reviewer": payload.reviewer}), "a": payload.reviewer})

    if payload.decision == "request_investigation":
        ref = f"INV-{datetime.now().strftime('%Y%m%d')}-{payload.entity_id}"
        existing = db.execute(text("SELECT 1 FROM property_monitor.investigation_records WHERE case_ref=:r"),
                              {"r": ref}).scalar()
        if not existing:
            parcel_id = None
            if payload.entity_type == "discrepancy":
                parcel_id = db.execute(text("""SELECT parcel_id FROM property_monitor.discrepancy_results
                                                WHERE id=:i"""), {"i": payload.entity_id}).scalar()
            elif payload.entity_type == "parcel":
                parcel_id = payload.entity_id
            db.execute(text("""
                INSERT INTO property_monitor.investigation_records
                  (case_ref, parcel_id, discrepancy_id, title, status, assigned_to)
                VALUES (:r,:p,:d,:t,'open',:a)"""),
                {"r": ref, "p": parcel_id,
                 "d": payload.entity_id if payload.entity_type == "discrepancy" else None,
                 "t": f"Field verification required — {payload.entity_type} {payload.entity_id}",
                 "a": payload.reviewer})

    db.execute(text("""INSERT INTO property_monitor.audit_log (actor, action, entity, entity_id, detail)
                       VALUES (:a,'verification',:e,:ei,CAST(:d AS jsonb))"""),
               {"a": payload.reviewer, "e": payload.entity_type, "ei": str(payload.entity_id),
                "d": json.dumps({"decision": payload.decision, "from": cur, "to": new_status})})
    db.commit()
    return {"verification_id": int(vid), "entity_type": payload.entity_type,
            "entity_id": payload.entity_id, "previous_status": cur,
            "new_status": new_status, "decision": payload.decision,
            "reviewer": payload.reviewer}


@router.get("/verification/history")
def verification_history(entity_type: str | None = None, entity_id: int | None = None,
                         db: Session = Depends(get_db), limit: int = 200):
    clauses, params = [], {}
    if entity_type:
        clauses.append("entity_type=:et"); params["et"] = entity_type
    if entity_id:
        clauses.append("entity_id=:ei"); params["ei"] = entity_id
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params["l"] = limit
    rows = db.execute(text(f"""
        SELECT id, entity_type, entity_id, previous_status, new_status, decision,
               reviewer, notes, decided_at
          FROM property_monitor.verification_history {where}
         ORDER BY id DESC LIMIT :l"""), params).all()
    return {"history": [{**dict(r._mapping), "decided_at": r.decided_at.isoformat()}
                        for r in rows]}


@router.get("/investigations")
def investigations(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT i.*, lp.external_id AS parcel_external_id, lp.parcel_category
          FROM property_monitor.investigation_records i
          LEFT JOIN property_monitor.land_parcels lp ON lp.id=i.parcel_id
         ORDER BY (i.priority = 'high') DESC, i.id DESC LIMIT 100""")).all()
    return {"investigations": [{**dict(r._mapping),
                                "created_at": r.created_at.isoformat(),
                                "updated_at": r.updated_at.isoformat()} for r in rows]}


@router.get("/review-queue")
def review_queue(db: Session = Depends(get_db)):
    """Everything awaiting a human decision, with its evidence weight."""
    from ..services.parcels import is_public_parcel_category

    disc = db.execute(text("""
        SELECT d.id, d.parcel_id, lp.external_id AS parcel_external_id, lp.parcel_category,
               lp.is_demonstration, d.overlap_area_sqm, d.affected_pct, d.status,
               d.change_region_id, c.change_type, c.confidence,
               (SELECT round(avg(e.quality_weight)::numeric,3)
                  FROM property_monitor.evidence e
                 WHERE e.change_region_id=d.change_region_id) AS mean_evidence_weight
          FROM property_monitor.discrepancy_results d
          JOIN property_monitor.land_parcels lp ON lp.id=d.parcel_id
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         WHERE d.status IN ('pending_review','potential_discrepancy')
         ORDER BY d.overlap_area_sqm DESC LIMIT 100""")).all()
    disc_list = []
    for r in disc:
        item = dict(r._mapping)
        is_pub = is_public_parcel_category(item.get("parcel_category"))
        item["is_public_land"] = is_pub
        item["triage_priority"] = (
            "high"
            if is_pub and item.get("change_type") in ("newly_detected_builtup", "expanded_builtup")
            else "normal"
        )
        disc_list.append(item)
    disc_list.sort(key=lambda x: (x["triage_priority"] != "high", -(x["overlap_area_sqm"] or 0)))

    regions = db.execute(text("""
        SELECT id, change_type, area_sqm, confidence, status, aoi_id
          FROM property_monitor.change_regions
         WHERE status IN ('candidate','pending_review')
         ORDER BY confidence DESC LIMIT 100""")).all()
    return {"discrepancies_awaiting_review": disc_list,
            "change_regions_awaiting_review": [dict(r._mapping) for r in regions],
            "note": "These are machine candidates. A reviewer decision is required before any "
                    "result can be described as a verified spatial overlap."}
