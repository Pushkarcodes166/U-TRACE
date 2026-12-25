-- U-TRACE :: Migration 002 — reference data & seed provenance
-- Idempotent. Seeds catalogue rows only (no geometry).

SET search_path TO property_monitor, public;

INSERT INTO data_sources (source_key, display_name, provider, source_url, license, resolution_m, reference_year, is_verified_truth, limitations)
VALUES
 ('sentinel2_l2a','Sentinel-2 L2A Surface Reflectance (Harmonized)','ESA / Copernicus via AWS Element84 Earth Search','https://registry.opendata.aws/sentinel-2-l2a-cogs/','Copernicus Open Access',10,2025,FALSE,
  '10 m pixels cannot resolve individual buildings. Spectral classes are model outputs, not legal findings.'),
 ('dynamic_world','Dynamic World V1 (near real-time land cover)','Google / WRI','https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_DYNAMICWORLD_V1','CC-BY-4.0',10,2024,FALSE,
  'Model predictions, not verified ground truth. No road/railway classes. Used here as an independent cross-check only.'),
 ('esa_worldcover','ESA WorldCover 10 m 2021 v200','ESA','https://esa-worldcover.org/','CC BY 4.0',10,2021,FALSE,
  'Static 2021 product; not suitable for 2025-26 change detection. Reference layer only.'),
 ('osm_reference','OpenStreetMap road & railway reference layers','OpenStreetMap contributors','https://www.openstreetmap.org/','ODbL 1.0',NULL,NULL,FALSE,
  'Road/railway centrelines are not cadastral boundaries. Extraction date recorded per import.'),
 ('mumbai_boundary_gbopen','Mumbai district boundary','geoBoundaries (gbOpen), derived from OSM/administrative sources','https://www.geoboundaries.org/','ODbL 1.0',NULL,2024,FALSE,
  'District-level boundary. PROVISIONAL study boundary only — not a legal municipal or cadastral boundary.'),
 ('demo_parcels','U-TRACE demonstration parcel set','U-TRACE project (synthetic)',NULL,'Project-internal demonstration data',NULL,NULL,FALSE,
  'SYNTHETIC demonstration geometry. Not real BMC property records. Must never be presented as legal parcel boundaries.'),
 ('cadastral_test','Cadastral geometry ingestion test set','Public state cadastral download (Nanded) — geometry test only',NULL,'Government open data (as published)',NULL,NULL,FALSE,
  'Used only to test importer throughput and geometry quality. NOT Mumbai coverage.')
ON CONFLICT (source_key) DO UPDATE
  SET display_name = EXCLUDED.display_name,
      provider = EXCLUDED.provider,
      limitations = EXCLUDED.limitations,
      is_verified_truth = EXCLUDED.is_verified_truth;

INSERT INTO roles (role_key, label, permissions) VALUES
 ('analyst','GIS Analyst','["view","run_analysis","export"]'),
 ('reviewer','Verification Reviewer','["view","review","export","generate_report"]'),
 ('admin','System Administrator','["view","review","export","generate_report","configure","import"]')
ON CONFLICT (role_key) DO NOTHING;

INSERT INTO users (username, display_name, role_id)
SELECT 'demo.analyst','Demo Analyst', id FROM roles WHERE role_key='analyst'
ON CONFLICT (username) DO NOTHING;
INSERT INTO users (username, display_name, role_id)
SELECT 'demo.reviewer','Demo Reviewer', id FROM roles WHERE role_key='reviewer'
ON CONFLICT (username) DO NOTHING;
