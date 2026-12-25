-- Add the asynchronous end-to-end AOI classification/screening workflow.
-- Safe to re-run: replace the generated CHECK constraint with the expanded set.
ALTER TABLE property_monitor.analysis_jobs
    DROP CONSTRAINT IF EXISTS analysis_jobs_job_type_check;

ALTER TABLE property_monitor.analysis_jobs
    ADD CONSTRAINT analysis_jobs_job_type_check
    CHECK (job_type IN (
        'satellite_acquire', 'landcover_classify', 'change_detection',
        'parcel_import', 'encroachment_analysis', 'report_generation',
        'aoi_analysis'
    ));
