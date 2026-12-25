-- U-TRACE :: Migration 007 — live public MCGM SAC building layer provenance
-- Idempotent. This is a public building-footprint layer, not cadastral parcel data.

SET search_path TO property_monitor, public;

INSERT INTO data_sources (
    source_key, display_name, provider, source_url, license,
    resolution_m, reference_year, is_verified_truth, limitations
)
VALUES (
    'mybmc_building_sac',
    'SAC Buildings (public MCGM GIS Feature Layer)',
    'MCGM GIS IT (public ArcGIS item owner: gis_it_mcgm)',
    'https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/SAC_Buildings/FeatureServer/0',
    'Not stated in the public layer item metadata',
    NULL, NULL, FALSE,
    'Queried live by selected AOI. Records are building-footprint features intersecting the AOI, not cadastral parcels or a verified unique-building count. Some records have no SAC_NUMBER. BMC describes MyBMC ID as SAC-based, but this specific GIS layer is not confirmed as the citizen portal backing source and no individual SAC value has been portal-checked. Public building-level attributes only; no applicant, taxpayer, account-holder, licence-holder or editor/user details are returned. Attributes are not legal title, ownership, safety or compliance findings.'
)
ON CONFLICT (source_key) DO UPDATE
  SET display_name = EXCLUDED.display_name,
      provider = EXCLUDED.provider,
      source_url = EXCLUDED.source_url,
      license = EXCLUDED.license,
      is_verified_truth = EXCLUDED.is_verified_truth,
      limitations = EXCLUDED.limitations;
