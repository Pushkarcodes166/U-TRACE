import { endpoints } from '../lib/api'
import { fmtDateTime } from '../lib/format'
import { Card, Disclaimer, ErrorBox, Field, Json, Loading, PageHeader, useAsync } from '../components/ui'

export default function Settings() {
  const status = useAsync(() => endpoints.systemStatus(), [])
  const health = useAsync(() => endpoints.health(), [])

  return (
    <div className="space-y-4">
      <PageHeader
        title="Settings"
        subtitle="Read-only view of the running configuration, dependency health and database state. Operational values are set through environment variables, not from the browser."
        right={<button className="btn" onClick={() => { status.reload(); health.reload() }}>Re-check</button>}
      />

      {status.error && <ErrorBox error={status.error} onRetry={status.reload} />}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Card title="Dependency health">
          {health.data ? (
            <div className="space-y-0.5">
              <Field label="API status" value={
                <span className={health.data.status === 'ok' ? 'text-emerald-300' : 'text-amber-300'}>
                  {health.data.status}
                </span>} />
              <Field label="Version" value={health.data.version} />
              <Field label="Database connected" value={health.data.database?.connected ? 'yes' : 'NO'} />
              <Field label="PostGIS" value={health.data.database?.postgis_version} />
              <Field label="Tables in schema" value={health.data.database?.table_count} />
              <Field label="Model artifacts" value={health.data.model_artifacts} />
              <Field label="Offline mode" value={health.data.offline_mode ? 'enabled' : 'disabled'} />
              <Field label="Checked" value={fmtDateTime(health.data.checked_at)} />
            </div>
          ) : <Loading />}
        </Card>

        <Card title="Data counts (live)">
          {status.data ? (
            <div className="grid grid-cols-2 gap-x-4">
              {Object.entries(status.data.counts || {}).map(([k, v]) => (
                <Field key={k} label={k.replace(/_/g, ' ')} value={v} mono />
              ))}
            </div>
          ) : <Loading />}
        </Card>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Card title="Runtime configuration">
          {status.data ? (
            <>
              <Field label="Environment" value={status.data.environment} />
              <Field label="Metric CRS" value={status.data.config.metric_crs} />
              <Field label="Default spatial tolerance" value={`${status.data.config.default_tolerance_m} m`} />
              <Field label="Minimum mapping unit" value={`${status.data.config.min_mapping_unit_sqm} m²`} />
              <Field label="STAC endpoint" value={status.data.config.stac_url} />
              <Field label="Scene cache" value={`${status.data.cache.scenes} scenes at ${status.data.cache.path}`} />
              <Field label="Disk free" value={`${status.data.resources.disk_free_gb} GB of ${status.data.resources.disk_total_gb} GB`} />
            </>
          ) : <Loading />}
        </Card>

        <Card title="Active model">
          {status.data?.model ? (
            <div className="space-y-0.5">
              <Field label="Version tag" value={status.data.model.version_tag} mono />
              <Field label="Algorithm" value={String(status.data.model.algorithm).replace(/_/g, ' ')} />
              <Field label="Training rows" value={status.data.model.training_rows} mono />
              <Field label="Spatial macro-F1" value={status.data.model.spatial_macro_f1} mono />
              <Field label="Spatial accuracy" value={status.data.model.spatial_accuracy} mono />
              <Field label="Proxy labels" value={status.data.model.is_proxy_label ? 'yes — not field verified' : 'no'} />
              <Field label="Created" value={fmtDateTime(status.data.model.created)} />
            </div>
          ) : <p className="hint">No model registered.</p>}
        </Card>
      </div>

      <Card title="Raw status payload">
        {status.data ? <Json data={status.data} /> : <Loading />}
      </Card>

      <Card title="Operational notes">
        <ul className="text-[12px] space-y-1.5 list-disc pl-4 text-slate-300">
          <li>Credentials, if ever added, belong in <span className="mono">backend/.env</span> and are never sent to the browser.</li>
          <li>Long-running work always becomes a job row; the UI polls real status, never a simulated timer.</li>
          <li>Deleting an AOI is destructive and requires an explicit confirmation flag on the API.</li>
          <li>Model training stays out-of-process (<span className="mono">scripts/train_model.py</span>) so runs are auditable.</li>
        </ul>
        <Disclaimer>
          This build intentionally runs without any restricted government API. Adding one later should not change
          the data classes: authoritative geometry stays distinguishable from demonstration geometry at every layer.
        </Disclaimer>
      </Card>
    </div>
  )
}
