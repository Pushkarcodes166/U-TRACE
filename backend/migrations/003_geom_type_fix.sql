-- U-TRACE :: Migration 003 — geometry type corrections
-- Vectorised masks legitimately produce MultiPolygons (islands, courtyards).
-- Migration 001 typed two geometry columns as Polygon; widen them without
-- destroying any existing rows.

SET search_path TO property_monitor, public;

ALTER TABLE property_monitor.builtup_regions
  ALTER COLUMN geom TYPE geometry(MultiPolygon, 4326)
  USING ST_Multi(geom);

ALTER TABLE property_monitor.change_regions
  ALTER COLUMN geom TYPE geometry(MultiPolygon, 4326)
  USING ST_Multi(geom);

-- footprint of a scene can also be multipart
ALTER TABLE property_monitor.satellite_observations
  ALTER COLUMN footprint TYPE geometry(MultiPolygon, 4326)
  USING ST_Multi(footprint);
