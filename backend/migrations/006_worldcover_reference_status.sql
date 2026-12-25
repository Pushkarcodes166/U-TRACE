-- ESA WorldCover is now read on demand as a static reference baseline.
UPDATE property_monitor.data_sources
   SET limitations = 'Static 2021 v200 reference baseline read on demand for AOI analysis. Not current truth; no separate road class; not a protected-land or cadastral boundary.'
 WHERE source_key = 'esa_worldcover';
