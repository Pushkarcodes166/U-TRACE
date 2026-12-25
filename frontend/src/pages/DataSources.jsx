import { endpoints } from '../lib/api'
import { fmtDateTime } from '../lib/format'
import { Card, Disclaimer, ErrorBox, Field, Loading, PageHeader, useAsync } from '../components/ui'

const STATE_CLS = {
  connected: 'badge-green',
  populated: 'badge-green',
  partial: 'badge-amber',
  reference_only: 'badge-blue',
  empty: 'badge-grey',
  error: 'badge-red',
  unknown: 'badge-grey'
}

export default function DataSources() {
  const ds = useAsync(() => endpoints.dataSources(), [])
  const parcelSrc = useAsync(() => endpoints.parcelSources(), [])
  const status = useAsync(() => endpoints.systemStatus(), [])

  return (
    <div className="space-y-4">
      <PageHeader
        title="Data Sources"
        subtitle="Every layer the system can use, with its true status, licence and limitations. Nothing here is presented as verified ground truth when it is not."
      />

      {ds.error && <ErrorBox error={ds.error} onRetry={ds.reload} />}
      {ds.loading && <Loading />}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {(ds.data?.sources || []).map((s) => (
          <Card key={s.source_key}
            title={<span className="mono">{s.source_key}</span>}
            right={<span className={STATE_CLS[s.status?.state] || 'badge-grey'}>{s.status?.state || 'unknown'}</span>}>
            <div className="space-y-0.5">
              <Field label="Name" value={s.display_name} />
              <Field label="Provider" value={s.provider} />
              <Field label="Resolution" value={s.resolution_m ? `${Number(s.resolution_m)} m` : 'vector'} />
              <Field label="Licence" value={s.license} />
              <Field label="Verified ground truth" value={
                <span className={s.is_verified_truth ? 'text-emerald-300' : 'text-amber-300'}>
                  {s.is_verified_truth ? 'yes' : 'NO — prediction / proxy / reference'}
                </span>} />
              <Field label="Status detail" value={s.status?.detail} />
              {s.source_url && (
                <Field label="Reference" value={
                  <a href={s.source_url} target="_blank" rel="noreferrer" className="text-sky-300 underline break-all">
                    {s.source_url}
                  </a>} />
              )}
            </div>
            {s.limitations && (
              <p className="text-[11px] text-amber-200/85 mt-2 leading-relaxed border-l-2 border-amber-500/40 pl-2">
                {s.limitations}
              </p>
            )}
          </Card>
        ))}
      </div>

      <Card title="Parcel data classes" bodyClass="p-0">
        <div className="overflow-auto">
          <table className="table">
            <thead>
              <tr><th>Source key</th><th>Dataset</th><th>Data class</th><th className="text-right">Parcels loaded</th><th>Authority</th></tr>
            </thead>
            <tbody>
              {(parcelSrc.data?.sources || []).map((s) => (
                <tr key={s.id}>
                  <td className="mono text-[11px]">{s.source_key}</td>
                  <td className="text-[11.5px]">{s.display_name}</td>
                  <td>
                    <span className={s.data_class === 'authoritative_cadastral' ? 'badge-green'
                      : s.data_class === 'demonstration' ? 'badge-amber' : 'badge-grey'}>
                      {s.data_class.replace(/_/g, ' ')}
                    </span>
                  </td>
                  <td className="text-right mono">{s.parcel_count ?? 0}</td>
                  <td className="hint">{s.authority || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Card title="System configuration in use">
          {status.data ? (
            <>
              <Field label="Service" value={`${status.data.service} v${status.data.version}`} />
              <Field label="Database" value={`${status.data.database.database} · PostGIS ${status.data.database.postgis_version}`} />
              <Field label="Metric CRS" value={status.data.config.metric_crs} />
              <Field label="Default tolerance" value={`${status.data.config.default_tolerance_m} m`} />
              <Field label="Minimum mapping unit" value={`${status.data.config.min_mapping_unit_sqm} m²`} />
              <Field label="STAC endpoint" value={status.data.config.stac_url} />
              <Field label="Cached scenes" value={status.data.cache.scenes} />
              <Field label="Checked" value={fmtDateTime(status.data.checked_at)} />
            </>
          ) : <Loading />}
        </Card>

        <Card title="What is NOT available">
          <ul className="text-[12px] space-y-2 list-disc pl-4 text-slate-300">
            <li><strong>Authoritative Mumbai cadastral parcels.</strong> Not obtained. No authorised Mumbai city-survey GIS
              extract has been verified, so parcel analysis runs on clearly flagged demonstration geometry.</li>
            <li><strong>Mumbai DP2034 planning and reservation layers.</strong> The public material is published as PDF
              sheets; extracting and georeferencing them reliably was out of scope here. No planning-zone conflict
              claim is made anywhere in this build.</li>
            <li><strong>Google Earth Engine.</strong> The design specifies GEE collections. This deployment acquires the
              same Sentinel-2 L2A data through the open AWS Earth Search STAC catalogue instead, which needs no
              credentials and is reproducible offline once cached.</li>
            <li><strong>Dynamic World.</strong> Catalogued but not queried in this deployment. ESA WorldCover 2021 is read
              on demand as a static AOI reference; it is not real-time and is not verified local truth.</li>
            <li><strong>BMC property-tax records.</strong> Never integrated, and no taxpayer or ownership data is exposed.</li>
          </ul>
          <Disclaimer>
            Where an authoritative dataset is missing the system says so and falls back to labelled demonstration
            data rather than inventing parcels.
          </Disclaimer>
        </Card>
      </div>
    </div>
  )
}
