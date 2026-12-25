"""Report generation (PDF + CSV) for parcels and AOIs.

Reports always separate machine-derived observations from human verification, and
carry the data-provenance and limitation text needed to read them honestly.
"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from ..config import REPORT_DIR, settings

log = logging.getLogger("utrace.reporting")

NAVY = (0.09, 0.16, 0.28)
ACCENT = (0.85, 0.33, 0.12)
GREY = (0.42, 0.45, 0.5)


def _fmt(v, suffix="", nd=2):
    if v is None:
        return "—"
    try:
        return f"{float(v):,.{nd}f}{suffix}"
    except (TypeError, ValueError):
        return str(v)


def _table(rows, col_widths=None, header=True):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle

    t = Table(rows, colWidths=col_widths, hAlign="LEFT")
    style = [
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9ced6")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
                  ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    t.setStyle(TableStyle(style))
    return t


def _header(canvas, doc, title, subtitle):
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    canvas.saveState()
    canvas.setFillColor(colors.Color(*NAVY))
    canvas.rect(0, doc.pagesize[1] - 26 * mm, doc.pagesize[0], 26 * mm, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 16)
    canvas.drawString(16 * mm, doc.pagesize[1] - 12 * mm, "U-TRACE")
    canvas.setFont("Helvetica", 8)
    canvas.drawString(16 * mm, doc.pagesize[1] - 17 * mm,
                      "Urban Terrain, Remote-sensing and Encroachment Analysis & Change Evaluation")
    canvas.setFont("Helvetica-Bold", 10)
    canvas.drawString(16 * mm, doc.pagesize[1] - 22.5 * mm, title)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawRightString(doc.pagesize[0] - 16 * mm, doc.pagesize[1] - 12 * mm, subtitle)
    canvas.setFillColor(colors.Color(*GREY))
    canvas.setFont("Helvetica", 7)
    canvas.drawString(16 * mm, 10 * mm,
                      "Machine-generated findings require human verification. "
                      "Not a legal determination of ownership or encroachment.")
    canvas.drawRightString(doc.pagesize[0] - 16 * mm, 10 * mm,
                           f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def _styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib import colors

    ss = getSampleStyleSheet()
    ss.add(ParagraphStyle("UTSub", parent=ss["Heading2"], fontSize=10.5,
                          textColor=colors.Color(*NAVY), spaceBefore=9, spaceAfter=3))
    ss.add(ParagraphStyle("UTBody", parent=ss["BodyText"], fontSize=8.4, leading=11.4))
    ss.add(ParagraphStyle("UTSmall", parent=ss["BodyText"], fontSize=7.2, leading=9.4,
                          textColor=colors.Color(0.35, 0.38, 0.42)))
    ss.add(ParagraphStyle("UTWarn", parent=ss["BodyText"], fontSize=7.6, leading=10,
                          textColor=colors.Color(*ACCENT)))
    return ss


def parcel_report_pdf(db, parcel_id: int, out_path: Path, generated_by="system") -> dict:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer)

    row = db.execute(text("""
        SELECT lp.*, ps.source_key, ps.display_name AS source_name, ps.data_class,
               ps.authority, ps.license,
               ROUND(ST_Area(ST_Transform(lp.geom,32643))::numeric,2) AS computed_area_sqm
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
         WHERE lp.id=:i"""), {"i": parcel_id}).first()
    if not row:
        raise ValueError(f"parcel {parcel_id} not found")
    p = dict(row._mapping)

    idents = [dict(x._mapping) for x in db.execute(text("""
        SELECT id_type, id_value, is_primary FROM property_monitor.parcel_identifiers
         WHERE parcel_id=:i ORDER BY is_primary DESC"""), {"i": parcel_id}).all()]
    discs = [dict(x._mapping) for x in db.execute(text("""
        SELECT d.*, c.change_type, c.confidence AS region_confidence
          FROM property_monitor.discrepancy_results d
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         WHERE d.parcel_id=:i ORDER BY d.overlap_area_sqm DESC"""), {"i": parcel_id}).all()]
    evid = [dict(x._mapping) for x in db.execute(text("""
        SELECT evidence_type, title, quality_weight, source_key, created_at
          FROM property_monitor.evidence WHERE parcel_id=:i ORDER BY id DESC LIMIT 25"""),
        {"i": parcel_id}).all()]
    verif = [dict(x._mapping) for x in db.execute(text("""
        SELECT previous_status, new_status, decision, reviewer, notes, decided_at
          FROM property_monitor.verification_history
         WHERE entity_type='parcel' AND entity_id=:i ORDER BY id DESC LIMIT 10"""),
        {"i": parcel_id}).all()]

    ss = _styles()
    report_ref = f"RPT-PARCEL-{parcel_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    doc = SimpleDocTemplate(str(out_path), pagesize=A4, leftMargin=16 * mm, rightMargin=14 * mm,
                            topMargin=32 * mm, bottomMargin=16 * mm,
                            title=f"U-TRACE Parcel Report {report_ref}")
    story = []
    story.append(Paragraph(f"Parcel Discrepancy Report — {p['external_id']}", ss["Heading1"]))
    story.append(Paragraph(
        f"Generated {datetime.now():%d %b %Y %H:%M} · Reference {report_ref} · By {generated_by}",
        ss["UTSmall"]))
    story.append(Spacer(1, 6))

    if p["is_demonstration"]:
        story.append(Paragraph(
            "<b>DEMONSTRATION DATA.</b> This parcel is synthetic geometry created for system "
            "demonstration. It is NOT a real municipal cadastral parcel and no statement in this "
            "report refers to an actual property or an actual encroachment.", ss["UTWarn"]))
        story.append(Spacer(1, 5))

    story.append(Paragraph("1. Parcel identification", ss["UTSub"]))
    rows = [["Field", "Value"],
            ["Parcel ID (internal)", str(p["id"])],
            ["Source record ID", str(p["external_id"])],
            ["District / Taluka / Village", " / ".join(
                str(x) if x else "—" for x in (p["district"], p["taluka"], p["village"]))],
            ["Locality", str(p["locality"] or "—")],
            ["Category (as sourced)", str(p["parcel_category"] or "—")],
            ["Geometry quality", str(p["geometry_quality"])],
            ["Source dataset", f"{p['source_name']} ({p['data_class']})"],
            ["Authority", str(p.get("authority") or "—")],
            ["License", str(p.get("license") or "—")]]
    story.append(_table(rows, col_widths=[58 * mm, 118 * mm]))

    story.append(Paragraph("2. Identifiers from source records", ss["UTSub"]))
    if idents:
        story.append(_table([["Identifier type", "Value", "Primary"]] +
                            [[i["id_type"], i["id_value"], "yes" if i["is_primary"] else "no"]
                             for i in idents], col_widths=[50 * mm, 90 * mm, 36 * mm]))
    else:
        story.append(Paragraph("No identifiers were present in the source record. "
                               "U-TRACE does not invent missing identifiers.", ss["UTBody"]))

    story.append(Paragraph("3. Geometry and measurement basis", ss["UTSub"]))
    story.append(_table([
        ["Measure", "Value", "Basis"],
        ["Parcel area (computed)", _fmt(p["computed_area_sqm"], " m²", 2),
         "ST_Area after ST_Transform to EPSG:32643 (UTM 43N)"],
        ["Parcel area (stored)", _fmt(p["area_sqm"], " m²", 2), "as recorded at import"],
        ["Area in hectares", _fmt((p["computed_area_sqm"] or 0) / 10000, " ha", 4), "derived"],
        ["Metric CRS", settings.metric_crs, "projected CRS for Mumbai; no degree-based areas used"],
        ["Spatial tolerance", f"{settings.default_tolerance_m} m", "buffer applied in analysis"],
    ], col_widths=[46 * mm, 40 * mm, 90 * mm]))

    story.append(Paragraph("4. Machine-derived discrepancy results", ss["UTSub"]))
    if discs:
        rows = [["Region", "Change type", "Conf.", "Overlap m²", "Affected %", "Tolerance m", "Status"]]
        for d in discs:
            rows.append([str(d["change_region_id"]), str(d["change_type"] or "—"),
                         _fmt(d["region_confidence"], "", 2), _fmt(d["overlap_area_sqm"], "", 2),
                         _fmt(d["affected_pct"], "", 2), _fmt(d["tolerance_m"], "", 1),
                         str(d["status"])])
        story.append(_table(rows, col_widths=[16 * mm, 40 * mm, 13 * mm, 24 * mm,
                                                      20 * mm, 21 * mm, 40 * mm]))
        story.append(Paragraph(
            "Overlap area is computed in the metric CRS as ST_Area(ST_Intersection(parcel, "
            "change_region)). Affected percentage = 100 × overlap area / parcel area.", ss["UTSmall"]))
    else:
        story.append(Paragraph("No discrepancy analysis has been run for this parcel, or no "
                               "intersecting candidate regions were found.", ss["UTBody"]))

    story.append(Paragraph("5. Evidence register", ss["UTSub"]))
    if evid:
        story.append(_table([["Type", "Title", "Quality weight", "Source"]] +
                            [[e["evidence_type"], str(e["title"])[:78],
                              _fmt(e["quality_weight"], "", 2), str(e["source_key"] or "—")]
                             for e in evid], col_widths=[30 * mm, 86 * mm, 26 * mm, 34 * mm]))
    else:
        story.append(Paragraph("No evidence records attached.", ss["UTBody"]))

    story.append(Paragraph("6. Human verification record", ss["UTSub"]))
    if verif:
        story.append(_table([["Decision", "From → To", "Reviewer", "When"]] +
                            [[v["decision"], f"{v['previous_status']} → {v['new_status']}",
                              v["reviewer"], v["decided_at"].strftime("%d %b %Y %H:%M")]
                             for v in verif], col_widths=[40 * mm, 56 * mm, 36 * mm, 44 * mm]))
        story.append(Paragraph(
            "Only statuses recorded above are human-verified. All other results in this report "
            "are machine candidates.", ss["UTSmall"]))
    else:
        story.append(Paragraph(
            "<b>No human verification has been recorded.</b> Every result in section 4 is a "
            "machine-derived candidate.", ss["UTWarn"]))

    story.append(Paragraph("7. Data sources", ss["UTSub"]))
    story.append(_table([["Source", "Type", "Notes"],
                         ["Sentinel-2 L2A", "Satellite observation",
                          "10 m; cloud-masked; apparent built-up regions only"],
                         [p["source_name"], p["data_class"], str(p.get("license") or "—")]],
                        col_widths=[44 * mm, 40 * mm, 92 * mm]))

    story.append(Paragraph("8. Methodology and limitations", ss["UTSub"]))
    for txt in [
        "Land cover is classified per-pixel by a scikit-learn model trained on weak-label proxy "
        "data (spectral indices plus OpenStreetMap road/rail buffers). Labels are not field-verified.",
        "Change polygons are differences between two classifications at least one season apart, "
        "filtered by a minimum mapping unit and a spatial tolerance, and scored by a confidence "
        "expression whose factors are stored with each polygon.",
        "10 m Sentinel-2 imagery cannot resolve individual buildings. Outputs are described as "
        "apparent built-up regions, never as surveyed structures.",
        "A spatial overlap between a parcel and a detected built-up change is NOT evidence of "
        "illegal occupation, ownership, or a planning violation. Field verification by an "
        "authorised officer is required.",
        "Absence of a government record was never treated as proof of encroachment.",
    ]:
        story.append(Paragraph("• " + txt, ss["UTBody"]))

    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "U-TRACE v" + settings.app_version + " · " + settings.app_tagline, ss["UTSmall"]))

    doc.build(story,
              onFirstPage=lambda c, d: _header(c, d, "Parcel Discrepancy Report",
                                               f"Parcel {p['external_id']}"),
              onLaterPages=lambda c, d: _header(c, d, "Parcel Discrepancy Report",
                                                f"Parcel {p['external_id']}"))

    return {
        "report_ref": report_ref, "parcel_id": parcel_id,
        "external_id": p["external_id"], "is_demonstration": bool(p["is_demonstration"]),
        "discrepancies": len(discs), "evidence_items": len(evid),
        "verification_records": len(verif),
    }


def parcels_csv(db, out_path: Path, aoi_id: int | None = None) -> dict:
    sql = """
        SELECT lp.id, lp.external_id, lp.district, lp.taluka, lp.village, lp.locality,
               lp.parcel_category, lp.area_sqm, lp.geometry_quality, lp.is_demonstration,
               lp.verification_status, ps.source_key, ps.data_class,
               (SELECT count(*) FROM property_monitor.discrepancy_results d
                 WHERE d.parcel_id=lp.id) AS discrepancy_count,
               (SELECT COALESCE(sum(d.overlap_area_sqm),0)
                  FROM property_monitor.discrepancy_results d WHERE d.parcel_id=lp.id) AS overlap_sqm,
               ST_Y(ST_Centroid(lp.geom)) AS lat, ST_X(ST_Centroid(lp.geom)) AS lon,
               ST_AsText(lp.geom) AS wkt
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
         ORDER BY lp.id
    """
    rows = db.execute(text(sql)).all()
    with out_path.open("w", newline="") as fh:
        w = csv.writer(fh)
        if rows:
            w.writerow(list(rows[0]._mapping.keys()))
            for r in rows:
                w.writerow([r._mapping[k] for k in rows[0]._mapping.keys()])
    return {"rows": len(rows)}


def discrepancies_csv(db, out_path: Path) -> dict:
    """Discrepancy register. Parcels with no detected overlap are included with a
    zero/null row so the export is a true register, not only the positive cases."""
    rows = db.execute(text("""
        SELECT d.id AS discrepancy_id, d.parcel_id, lp.external_id AS parcel_external_id,
               lp.is_demonstration, d.change_region_id, c.change_type,
               c.confidence AS region_confidence, d.metric_crs, d.tolerance_m,
               d.parcel_area_sqm, d.overlap_area_sqm, d.beyond_tolerance_sqm,
               d.affected_pct, d.status, d.created_at
          FROM property_monitor.discrepancy_results d
          JOIN property_monitor.land_parcels lp ON lp.id=d.parcel_id
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         ORDER BY d.id""")).all()
    analysed_parcels = {r.parcel_id for r in rows}
    no_overlap = db.execute(text("""
        SELECT id AS parcel_id, external_id AS parcel_external_id, is_demonstration
          FROM property_monitor.land_parcels ORDER BY id""")).all()
    with out_path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["discrepancy_id", "parcel_id", "parcel_external_id", "is_demonstration",
                    "change_region_id", "change_type", "region_confidence", "metric_crs",
                    "tolerance_m", "parcel_area_sqm", "overlap_area_sqm",
                    "beyond_tolerance_sqm", "affected_pct", "status", "created_at"])
        for r in rows:
            m = r._mapping
            w.writerow([m[k] for k in m.keys()])
        written = len(rows)
        for p in no_overlap:
            if p.parcel_id not in analysed_parcels:
                w.writerow(["", p.parcel_id, p.parcel_external_id, p.is_demonstration,
                            "", "", "", "", "", "", 0, 0, 0, "not_analysed", ""])
                written += 1
    return {"rows": written, "discrepancy_rows": len(rows),
            "parcels_not_analysed": written - len(rows)}
