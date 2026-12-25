-- U-TRACE :: Migration 001 — core schema
-- Target: PostgreSQL 16 + PostGIS 3.4, database bmc_encroachment, schema property_monitor
-- Idempotent: safe to re-run. Never drops existing objects.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS property_monitor;
SET search_path TO property_monitor, public;

-- --------------------------------------------------------------------------
-- reference / provenance
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS data_sources (
    id                SERIAL PRIMARY KEY,
    source_key        TEXT UNIQUE NOT NULL,           -- 'sentinel2_l2a', 'dynamic_world', ...
    display_name      TEXT NOT NULL,
    provider          TEXT NOT NULL,
    source_url        TEXT,
    license           TEXT,
    resolution_m      NUMERIC,
    reference_year    INTEGER,
    is_verified_truth BOOLEAN NOT NULL DEFAULT FALSE, -- FALSE = model prediction or proxy
    limitations       TEXT,
    retrieved_at      TIMESTAMPTZ,
    UNIQUE (source_key)
);

CREATE TABLE IF NOT EXISTS model_versions (
    id                  SERIAL PRIMARY KEY,
    version_tag         TEXT UNIQUE NOT NULL,
    algorithm           TEXT NOT NULL,
    artifact_path       TEXT NOT NULL,
    feature_schema      JSONB NOT NULL,
    class_mapping       JSONB NOT NULL,               -- {"1":"Built-up",...}
    training_dataset    TEXT NOT NULL,
    training_rows       INTEGER,
    is_proxy_label      BOOLEAN NOT NULL DEFAULT TRUE,
    metrics             JSONB,
    notes               TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_active           BOOLEAN NOT NULL DEFAULT FALSE
);

-- --------------------------------------------------------------------------
-- AOI / tiles
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS aoi_regions (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    description   TEXT,
    aoi_type      TEXT NOT NULL DEFAULT 'user_polygon'
                  CHECK (aoi_type IN ('study_area','user_polygon','tile','rectangle','parcel')),
    -- Provisional = study boundary from a public source, NOT a legal municipal boundary
    boundary_kind TEXT NOT NULL DEFAULT 'provisional'
                  CHECK (boundary_kind IN ('provisional','authoritative','demonstration','user_drawn')),
    source_key    TEXT REFERENCES data_sources(source_key),
    parent_id     INTEGER REFERENCES aoi_regions(id) ON DELETE SET NULL,
    properties    JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom          geometry(MultiPolygon, 4326) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aoi_regions_geom_gix ON aoi_regions USING GIST (geom);
CREATE INDEX IF NOT EXISTS aoi_regions_parent_ix ON aoi_regions (parent_id);

-- --------------------------------------------------------------------------
-- satellite observations
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS satellite_observations (
    id                  SERIAL PRIMARY KEY,
    aoi_id              INTEGER REFERENCES aoi_regions(id) ON DELETE CASCADE,
    source_key          TEXT NOT NULL REFERENCES data_sources(source_key),
    platform            TEXT,                            -- 'Sentinel-2A'
    item_id             TEXT,                            -- STAC item id
    acquired_at         TIMESTAMPTZ NOT NULL,
    observation_date    DATE NOT NULL,
    cloud_cover_pct     NUMERIC,
    bands_available     JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- where the pixel/array cache actually lives, plus integrity info
    ingest_mode         TEXT NOT NULL DEFAULT 'stac_cog'
                        CHECK (ingest_mode IN ('stac_cog','gee','cached','demonstration','failed')),
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','running','completed','failed','cached')),
    pixel_size_m        NUMERIC,
    scene_path          TEXT,
    footprint           geometry(MultiPolygon, 4326),
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_detail        TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (aoi_id, item_id)
);
CREATE INDEX IF NOT EXISTS sat_obs_date_ix ON satellite_observations (observation_date);
CREATE INDEX IF NOT EXISTS sat_obs_aoi_ix ON satellite_observations (aoi_id);
CREATE INDEX IF NOT EXISTS sat_obs_fp_gix ON satellite_observations USING GIST (footprint);

-- --------------------------------------------------------------------------
-- land-cover predictions
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS landuse_predictions (
    id                SERIAL PRIMARY KEY,
    observation_id    INTEGER NOT NULL REFERENCES satellite_observations(id) ON DELETE CASCADE,
    model_version_id  INTEGER NOT NULL REFERENCES model_versions(id),
    aoi_id            INTEGER REFERENCES aoi_regions(id),
    feature_set       JSONB NOT NULL,
    raster_path       TEXT,                            -- GeoTIFF of class ids
    probability_path  TEXT,                            -- GeoTIFF of max class probability
    raster_crs        TEXT,
    raster_width      INTEGER,
    raster_height     INTEGER,
    pixel_size_m      NUMERIC,
    class_pixel_counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    class_area_ha      JSONB NOT NULL DEFAULT '{}'::jsonb,
    mean_confidence   NUMERIC,
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending','running','completed','failed')),
    error_detail      TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS lc_pred_obs_ix ON landuse_predictions (observation_id);

-- --------------------------------------------------------------------------
-- built-up candidate regions + temporal change
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS builtup_regions (
    id                  SERIAL PRIMARY KEY,
    prediction_id       INTEGER NOT NULL REFERENCES landuse_predictions(id) ON DELETE CASCADE,
    observation_id      INTEGER NOT NULL REFERENCES satellite_observations(id) ON DELETE CASCADE,
    aoi_id              INTEGER REFERENCES aoi_regions(id),
    geom                geometry(Polygon, 4326) NOT NULL,
    area_sqm            NUMERIC NOT NULL CHECK (area_sqm > 0),
    mean_confidence     NUMERIC,
    class_id            INTEGER NOT NULL DEFAULT 1,     -- 1 = Built-up
    label               TEXT NOT NULL DEFAULT 'apparent_builtup_region',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS builtup_regions_geom_gix ON builtup_regions USING GIST (geom);
CREATE INDEX IF NOT EXISTS builtup_regions_obs_ix ON builtup_regions (observation_id);

CREATE TABLE IF NOT EXISTS change_regions (
    id                 SERIAL PRIMARY KEY,
    aoi_id             INTEGER REFERENCES aoi_regions(id),
    earlier_observation_id INTEGER NOT NULL REFERENCES satellite_observations(id),
    later_observation_id   INTEGER NOT NULL REFERENCES satellite_observations(id),
    change_type        TEXT NOT NULL CHECK (change_type IN
                       ('newly_detected_builtup','expanded_builtup','persistent_builtup',
                        'removed_builtup','uncertain_change')),
    geom               geometry(Polygon, 4326) NOT NULL,
    area_sqm           NUMERIC NOT NULL CHECK (area_sqm > 0),
    confidence         NUMERIC NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    confidence_factors JSONB NOT NULL DEFAULT '{}'::jsonb,  -- explainable components
    persistence_score  NUMERIC,
    min_area_sqm       NUMERIC NOT NULL DEFAULT 500,
    status             TEXT NOT NULL DEFAULT 'candidate'
                       CHECK (status IN ('candidate','pending_review','verified','rejected','insufficient_data')),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS change_regions_geom_gix ON change_regions USING GIST (geom);
CREATE INDEX IF NOT EXISTS change_regions_type_ix ON change_regions (change_type, status);

CREATE TABLE IF NOT EXISTS region_history (
    id               SERIAL PRIMARY KEY,
    change_region_id INTEGER NOT NULL REFERENCES change_regions(id) ON DELETE CASCADE,
    event_type       TEXT NOT NULL,     -- 'detected','matched','expanded','merged','split','status_change'
    detail           JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor            TEXT NOT NULL DEFAULT 'system',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS region_lineage (
    id             SERIAL PRIMARY KEY,
    parent_region_id INTEGER REFERENCES change_regions(id) ON DELETE CASCADE,
    child_region_id  INTEGER REFERENCES change_regions(id) ON DELETE CASCADE,
    relation       TEXT NOT NULL CHECK (relation IN ('split','merge','expansion','continuation')),
    overlap_ratio  NUMERIC,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- --------------------------------------------------------------------------
-- planning / reservation zones
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS planning_zones (
    id             SERIAL PRIMARY KEY,
    zone_code      TEXT,
    zone_name      TEXT,
    zone_type      TEXT NOT NULL DEFAULT 'unknown'
                   CHECK (zone_type IN ('reservation','road','zoning','public_purpose','unknown')),
    source_key     TEXT REFERENCES data_sources(source_key),
    source_date    DATE,
    designations   JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom           geometry(MultiPolygon, 4326) NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS planning_zones_geom_gix ON planning_zones USING GIST (geom);

-- --------------------------------------------------------------------------
-- land parcels (cadastral)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parcel_sources (
    id             SERIAL PRIMARY KEY,
    source_key     TEXT UNIQUE NOT NULL,
    display_name   TEXT NOT NULL,
    authority      TEXT,
    district       TEXT,
    taluka         TEXT,
    village        TEXT,
    -- The distinction that keeps the project honest
    data_class     TEXT NOT NULL CHECK (data_class IN
                   ('authoritative_cadastral','open_reference','demonstration','geometry_test')),
    license        TEXT,
    source_date    DATE,
    record_count   INTEGER,
    geometry_count INTEGER,
    notes          TEXT,
    retrieved_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS land_parcels (
    id                 BIGSERIAL PRIMARY KEY,
    parcel_source_id   INTEGER NOT NULL REFERENCES parcel_sources(id),
    external_id        TEXT NOT NULL,          -- native id in source dataset
    district           TEXT,
    taluka             TEXT,
    village            TEXT,
    locality           TEXT,
    parcel_category    TEXT,
    area_sqm           NUMERIC,
    geometry_quality   TEXT NOT NULL DEFAULT 'unassessed'
                       CHECK (geometry_quality IN ('valid','repaired','invalid','unassessed','sliver')),
    is_demonstration   BOOLEAN NOT NULL DEFAULT FALSE,
    verification_status TEXT NOT NULL DEFAULT 'pending_review'
                       CHECK (verification_status IN
                       ('no_detected_overlap','pending_review','potential_discrepancy',
                        'verified_overlap','insufficient_data','rejected')),
    source_date        DATE,
    imported_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    geom               geometry(MultiPolygon, 4326) NOT NULL,
    properties         JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (parcel_source_id, external_id)
);
CREATE INDEX IF NOT EXISTS land_parcels_geom_gix ON land_parcels USING GIST (geom);
CREATE INDEX IF NOT EXISTS land_parcels_village_ix ON land_parcels (district, taluka, village);

-- Identifiers kept in their own table: a source may carry several, and we must
-- never invent missing ones.
CREATE TABLE IF NOT EXISTS parcel_identifiers (
    id            BIGSERIAL PRIMARY KEY,
    parcel_id     BIGINT NOT NULL REFERENCES land_parcels(id) ON DELETE CASCADE,
    id_type       TEXT NOT NULL CHECK (id_type IN
                  ('survey_no','cts_no','plot_no','village_code','ulpin','mouza','other')),
    id_value      TEXT NOT NULL,
    is_primary    BOOLEAN NOT NULL DEFAULT FALSE,
    source_field  TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS parcel_ident_lookup_ix ON parcel_identifiers (id_type, id_value);
CREATE INDEX IF NOT EXISTS parcel_ident_parcel_ix ON parcel_identifiers (parcel_id);

CREATE TABLE IF NOT EXISTS parcel_geometry_versions (
    id          BIGSERIAL PRIMARY KEY,
    parcel_id   BIGINT NOT NULL REFERENCES land_parcels(id) ON DELETE CASCADE,
    version_no  INTEGER NOT NULL,
    geom        geometry(MultiPolygon, 4326) NOT NULL,
    change_type TEXT NOT NULL,   -- 'import','repair','manual_correction'
    repair_note TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (parcel_id, version_no)
);

CREATE TABLE IF NOT EXISTS parcel_import_jobs (
    id               SERIAL PRIMARY KEY,
    job_ref          TEXT UNIQUE NOT NULL,
    source_key       TEXT REFERENCES parcel_sources(source_key),
    file_name        TEXT NOT NULL,
    file_format      TEXT NOT NULL,
    data_class       TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued','running','completed','failed','partial')),
    total_records    INTEGER NOT NULL DEFAULT 0,
    processed_records INTEGER NOT NULL DEFAULT 0,
    inserted_records INTEGER NOT NULL DEFAULT 0,
    updated_records  INTEGER NOT NULL DEFAULT 0,
    duplicate_records INTEGER NOT NULL DEFAULT 0,
    invalid_records  INTEGER NOT NULL DEFAULT 0,
    repaired_records INTEGER NOT NULL DEFAULT 0,
    source_crs       TEXT,
    resumable_state  JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_log        JSONB NOT NULL DEFAULT '[]'::jsonb,
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- --------------------------------------------------------------------------
-- discrepancy / encroachment analysis
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS discrepancy_results (
    id                 SERIAL PRIMARY KEY,
    parcel_id          BIGINT REFERENCES land_parcels(id) ON DELETE CASCADE,
    aoi_id             INTEGER REFERENCES aoi_regions(id),
    change_region_id   INTEGER REFERENCES change_regions(id) ON DELETE SET NULL,
    builtup_region_id  INTEGER REFERENCES builtup_regions(id) ON DELETE SET NULL,
    analysis_type      TEXT NOT NULL DEFAULT 'parcel_builtup_overlap'
                       CHECK (analysis_type IN ('parcel_builtup_overlap','parcel_change_overlap',
                                                'parcel_planning_conflict','aoi_level')),
    metric_crs         TEXT NOT NULL,               -- e.g. 'EPSG:32643'
    tolerance_m        NUMERIC NOT NULL DEFAULT 0,
    parcel_area_sqm    NUMERIC,
    overlap_area_sqm   NUMERIC NOT NULL DEFAULT 0,
    beyond_tolerance_sqm NUMERIC NOT NULL DEFAULT 0,
    affected_pct       NUMERIC,
    method             TEXT NOT NULL,               -- sql text / description of the operation
    provenance         JSONB NOT NULL DEFAULT '{}'::jsonb,
    status             TEXT NOT NULL DEFAULT 'pending_review'
                       CHECK (status IN ('no_detected_overlap','pending_review',
                                         'potential_discrepancy','verified_overlap',
                                         'insufficient_data','rejected')),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS discrepancy_parcel_ix ON discrepancy_results (parcel_id);
CREATE INDEX IF NOT EXISTS discrepancy_status_ix ON discrepancy_results (status);

CREATE TABLE IF NOT EXISTS occupation_observations (
    id             SERIAL PRIMARY KEY,
    parcel_id      BIGINT REFERENCES land_parcels(id) ON DELETE CASCADE,
    observation_id INTEGER REFERENCES satellite_observations(id),
    observation_date DATE NOT NULL,
    builtup_pct    NUMERIC,
    vegetation_pct NUMERIC,
    water_pct      NUMERIC,
    bare_pct       NUMERIC,
    detail         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS occupation_parcel_ix ON occupation_observations (parcel_id, observation_date);

-- --------------------------------------------------------------------------
-- evidence + human verification
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evidence (
    id                SERIAL PRIMARY KEY,
    evidence_type     TEXT NOT NULL CHECK (evidence_type IN
                      ('satellite_observation','landcover_prediction','change_region',
                       'parcel_record','planning_layer','osm_reference',
                       'document_upload','field_note','reviewer_note','analysis_result')),
    title             TEXT NOT NULL,
    description       TEXT,
    parcel_id         BIGINT REFERENCES land_parcels(id) ON DELETE SET NULL,
    change_region_id  INTEGER REFERENCES change_regions(id) ON DELETE SET NULL,
    discrepancy_id    INTEGER REFERENCES discrepancy_results(id) ON DELETE SET NULL,
    observation_id    INTEGER REFERENCES satellite_observations(id) ON DELETE SET NULL,
    source_key        TEXT REFERENCES data_sources(source_key),
    -- every evidence row states how much it should be trusted
    quality_weight    NUMERIC NOT NULL DEFAULT 0.5 CHECK (quality_weight BETWEEN 0 AND 1),
    payload           JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom              geometry(Geometry, 4326),
    created_by        TEXT NOT NULL DEFAULT 'system',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS evidence_parcel_ix ON evidence (parcel_id);
CREATE INDEX IF NOT EXISTS evidence_change_ix ON evidence (change_region_id);
CREATE INDEX IF NOT EXISTS evidence_geom_gix ON evidence USING GIST (geom);

CREATE TABLE IF NOT EXISTS investigation_records (
    id             SERIAL PRIMARY KEY,
    case_ref       TEXT UNIQUE NOT NULL,
    parcel_id      BIGINT REFERENCES land_parcels(id) ON DELETE SET NULL,
    discrepancy_id INTEGER REFERENCES discrepancy_results(id) ON DELETE SET NULL,
    title          TEXT NOT NULL,
    priority       TEXT NOT NULL DEFAULT 'normal'
                   CHECK (priority IN ('low','normal','high')),
    status         TEXT NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open','in_progress','awaiting_field','closed')),
    assigned_to    TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS verification_history (
    id             BIGSERIAL PRIMARY KEY,
    entity_type    TEXT NOT NULL CHECK (entity_type IN ('discrepancy','change_region','parcel')),
    entity_id      BIGINT NOT NULL,
    previous_status TEXT,
    new_status     TEXT NOT NULL,
    decision       TEXT NOT NULL CHECK (decision IN
                   ('pending_review','verified_overlap','rejected','insufficient_data','request_investigation')),
    reviewer       TEXT NOT NULL,
    notes          TEXT,
    decided_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS verification_entity_ix ON verification_history (entity_type, entity_id);

-- --------------------------------------------------------------------------
-- jobs / reporting
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analysis_jobs (
    id           SERIAL PRIMARY KEY,
    job_ref      TEXT UNIQUE NOT NULL,
    job_type     TEXT NOT NULL CHECK (job_type IN
                 ('satellite_acquire','landcover_classify','change_detection',
                  'parcel_import','encroachment_analysis','report_generation')),
    status       TEXT NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued','running','completed','failed','cancelled')),
    progress_pct INTEGER NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
    stage        TEXT,
    params       JSONB NOT NULL DEFAULT '{}'::jsonb,
    result       JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_detail TEXT,
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS analysis_jobs_status_ix ON analysis_jobs (status, created_at DESC);

CREATE TABLE IF NOT EXISTS generated_reports (
    id             SERIAL PRIMARY KEY,
    report_ref     TEXT UNIQUE NOT NULL,
    report_type    TEXT NOT NULL CHECK (report_type IN ('parcel','aoi','system')),
    parcel_id      BIGINT REFERENCES land_parcels(id) ON DELETE SET NULL,
    aoi_id         INTEGER REFERENCES aoi_regions(id) ON DELETE SET NULL,
    file_format    TEXT NOT NULL CHECK (file_format IN ('pdf','csv')),
    file_path      TEXT NOT NULL,
    file_size      BIGINT,
    content_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    generated_by   TEXT NOT NULL DEFAULT 'system',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- --------------------------------------------------------------------------
-- users / roles (kept minimal: no credentials, project demo scope)
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
    id        SERIAL PRIMARY KEY,
    role_key  TEXT UNIQUE NOT NULL,
    label     TEXT NOT NULL,
    permissions JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE IF NOT EXISTS users (
    id           SERIAL PRIMARY KEY,
    username     TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    role_id      INTEGER REFERENCES roles(id),
    is_active    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- --------------------------------------------------------------------------
-- audit log
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id         BIGSERIAL PRIMARY KEY,
    actor      TEXT NOT NULL DEFAULT 'system',
    action     TEXT NOT NULL,
    entity     TEXT,
    entity_id  TEXT,
    detail     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- timestamps trigger for investigations
CREATE OR REPLACE FUNCTION property_monitor.touch_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_investigation_touch ON property_monitor.investigation_records;
CREATE TRIGGER trg_investigation_touch BEFORE UPDATE ON property_monitor.investigation_records
FOR EACH ROW EXECUTE FUNCTION property_monitor.touch_updated_at();
