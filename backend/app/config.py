"""U-TRACE backend configuration.

Everything is environment-driven with safe local defaults so the project runs
on a fresh machine without editing code.
"""
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent          # backend/
PROJECT_DIR = BASE_DIR.parent                               # repo root
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
REFERENCE_DIR = DATA_DIR / "reference"
ARTIFACT_DIR = BASE_DIR / "artifacts"
REPORT_DIR = ARTIFACT_DIR / "reports"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    app_name: str = "U-TRACE"
    app_tagline: str = "AI-Powered Urban Land Monitoring and Spatial Encroachment Intelligence"
    app_version: str = "1.0.0"
    environment: str = "development"

    # Database -------------------------------------------------------------
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "bmc_encroachment"
    db_user: str = "postgres"
    db_password: str = ""
    db_schema: str = "property_monitor"

    # Spatial --------------------------------------------------------------
    metric_crs: str = "EPSG:32643"     # UTM 43N — correct for Mumbai
    default_tolerance_m: float = 2.0
    min_mapping_unit_sqm: float = 500.0

    # External services ----------------------------------------------------
    stac_url: str = "https://earth-search.aws.element84.com/v1"
    stac_collection: str = "sentinel-2-l2a"
    http_timeout_s: int = 45
    http_retries: int = 2
    offline_mode: bool = False          # force cached-only operation
    # Public MCGM GIS IT SAC Buildings Feature Layer used for AOI-scoped building lookup.
    bmc_buildings_layer_url: str = (
        "https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/"
        "SAC_Buildings/FeatureServer/0"
    )
    # Separate public BUID/IPVS layer used to cross-check SAC values and footprints.
    # This is a cross-layer check only; it is not a direct lookup in the MyBMC citizen app.
    bmc_buildings_id_check_layer_url: str = (
        "https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/"
        "IPVS_Building_SAC/FeatureServer/1"
    )

    # CORS -----------------------------------------------------------------
    cors_origins: str = "*"

    @property
    def database_url(self) -> str:
        auth = self.db_user
        if self.db_password:
            auth = f"{self.db_user}:{self.db_password}"
        return (
            f"postgresql+psycopg2://{auth}@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

for _p in (CACHE_DIR, REFERENCE_DIR, ARTIFACT_DIR, REPORT_DIR):
    _p.mkdir(parents=True, exist_ok=True)
