-- U-TRACE :: Migration 008 — public BUID/IPVS cross-check provenance
-- This layer is used only to compare SAC_NUMBER and polygon geometry. It is not a
-- direct MyBMC citizen-portal lookup and may share upstream records with the primary layer.

SET search_path TO property_monitor, public;

INSERT INTO data_sources (
    source_key, display_name, provider, source_url, license,
    resolution_m, reference_year, is_verified_truth, limitations
)
VALUES (
    'mybmc_building_sac_crosscheck',
    'IPVS Building SAC (BUID/IPVS public cross-check layer)',
    'Public ArcGIS feature service (item tag/snippet: BUID/IPVS; owner: amrit.kumar)',
    'https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/IPVS_Building_SAC/FeatureServer/1',
    'Not stated in the public layer item metadata',
    NULL, NULL, FALSE,
    'Queried only for SAC_NUMBER and polygon geometry to compare with selected-AOI SAC Buildings features. Exact SAC_NUMBER plus topological geometry matches are cross-layer consistency checks, not a direct MyBMC citizen-portal verification. The two layers may share upstream records and are not independent ground truth. User, taxpayer, permit and editor fields are not requested.'
)
ON CONFLICT (source_key) DO UPDATE
  SET display_name = EXCLUDED.display_name,
      provider = EXCLUDED.provider,
      source_url = EXCLUDED.source_url,
      license = EXCLUDED.license,
      is_verified_truth = EXCLUDED.is_verified_truth,
      limitations = EXCLUDED.limitations;
