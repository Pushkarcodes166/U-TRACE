"""Shared request/response schemas."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class HealthOut(BaseModel):
    status: str
    service: str
    version: str


class AoiCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    description: Optional[str] = None
    aoi_type: Literal["user_polygon", "rectangle", "tile", "study_area", "parcel"] = "user_polygon"
    boundary_kind: Literal["provisional", "authoritative", "demonstration", "user_drawn"] = "user_drawn"
    # GeoJSON Polygon/MultiPolygon in EPSG:4326
    geometry: dict
    properties: dict = Field(default_factory=dict)
    parent_id: Optional[int] = None


class AoiOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    aoi_type: str
    boundary_kind: str
    area_sqm: Optional[float] = None
    geometry: dict
    created_at: datetime | str


class AcquireRequest(BaseModel):
    aoi_id: int
    start_date: date
    end_date: date
    n_periods: int = Field(2, ge=1, le=4)
    max_cloud_pct: float = Field(20.0, ge=0, le=100)


class ClassifyRequest(BaseModel):
    observation_id: int


class AoiAnalysisRequest(BaseModel):
    lookback_days: int = Field(365, ge=90, le=1825)
    max_cloud_pct: float = Field(35.0, ge=0, le=100)
    confidence_threshold: float = Field(0.60, ge=0.10, le=0.99)
    min_candidate_area_sqm: float = Field(500.0, gt=0, le=50000)


class ChangeRequest(BaseModel):
    aoi_id: int
    earlier_observation_id: int
    later_observation_id: int
    min_area_sqm: float = Field(500.0, gt=0)
    tolerance_m: float = Field(2.0, ge=0)


class ParcelImportRequest(BaseModel):
    source_key: str
    data_class: Literal["authoritative_cadastral", "open_reference", "demonstration", "geometry_test"]
    file_path: Optional[str] = None       # optional: import an existing path
    generate_demo: bool = False
    demo_bbox: Optional[list[float]] = None
    rows: int = Field(6, ge=1, le=40)
    cols: int = Field(8, ge=1, le=40)
    field_map: dict = Field(default_factory=dict)


class EncroachmentRequest(BaseModel):
    parcel_id: int
    change_region_ids: Optional[list[int]] = None
    tolerance_m: Optional[float] = Field(None, ge=0)
    metric_crs: Optional[str] = None


class EvidenceCreate(BaseModel):
    evidence_type: str
    title: str = Field(..., min_length=3)
    description: Optional[str] = None
    parcel_id: Optional[int] = None
    change_region_id: Optional[int] = None
    discrepancy_id: Optional[int] = None
    observation_id: Optional[int] = None
    source_key: Optional[str] = None
    quality_weight: float = Field(0.5, ge=0, le=1)
    payload: dict = Field(default_factory=dict)
    geometry: Optional[dict] = None
    created_by: str = "analyst"


class VerificationCreate(BaseModel):
    entity_type: Literal["discrepancy", "change_region", "parcel"]
    entity_id: int
    decision: Literal["pending_review", "verified_overlap", "rejected",
                      "insufficient_data", "request_investigation"]
    reviewer: str = Field(..., min_length=2)
    notes: Optional[str] = None


class ReportRequest(BaseModel):
    report_type: Literal["parcel", "aoi", "system"]
    parcel_id: Optional[int] = None
    aoi_id: Optional[int] = None
    file_format: Literal["pdf", "csv"] = "pdf"
    generated_by: str = "analyst"
