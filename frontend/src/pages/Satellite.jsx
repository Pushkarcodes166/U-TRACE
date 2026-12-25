import { useEffect, useState } from 'react'
import { endpoints, pollJob } from '../lib/api'
import { fmtDate, fmtDateTime } from '../lib/format'
import { Card, ErrorBox, Field, JobProgress, Loading, PageHeader, useAsync } from '../components/ui'

export default function Satellite() {
  const aois = useAsync(() => endpoints.aois(), [])
  const jobs = useAsync(() => endpoints.jobs(), [])
  const [aoiId, setAoiId] = useState(null)
  const [start, setStart] = useState('2025-01-01')
  const [end, setEnd] = useState('2025-06-30')
  const [cloud, setCloud] = useState(25)
  const [search, setSearch] = useState(null)
  const [searching, setSearching] = useState(false)
  const [searchErr, setSearchErr] = useState(null)
  const [job, setJob] = useState(null)
  const [busy, setBusy] = useState(false)
  const [observations, setObservations] = useState([])

  useEffect(() => {
    if (!aoiId && aois.data?.aois?.length) setAoiId(aois.data.aois[0].id)
  }, [aois.data, aoiId])

  const loadObs = () => endpoints.observations(aoiId ? { aoi_id: aoiId } : {})
    .then((d) => setObservations(d.observations || [])).catch(() => setObservations([]))

  useEffect(() => { if (aoiId) loadObs() }, [aoiId]) // eslint-disable-line react-hooks/exhaustive-deps

  const runSearch = async () => {
    setSearching(true); setSearchErr(null); setSearch(null)
    try {
      setSearch(await endpoints.searchCatalogue({
        aoi_id: aoiId, start_date: start, end_date: end, max_cloud_pct: cloud
      }))
    } catch (e) { setSearchErr(e) } finally { setSearching(false) }
  }

  const runAcquire = async () => {
    setBusy(true); setJob(null)
    try {
      const r = await endpoints.acquire({
        aoi_id: aoiId, start_date: start, end_date: end, n_periods: 2, max_cloud_pct: cloud
      })
      const final = await pollJob(r.job_id, { onUpdate: setJob })
      setJob(final)
      await loadObs(); await jobs.reload()
    } catch (e) {
      setJob({ status: 'failed', progress_pct: 100, job_type: 'satellite_acquire', error_detail: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title="Satellite Monitoring"
        subtitle="Live catalogue search against the Sentinel-2 L2A collection on AWS Earth Search (no credentials required). Pixels are read as Cloud-Optimised GeoTIFF windows and cached locally so the pipeline is reproducible offline."
      />

      <Card title="Acquisition">
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 items-end">
          <div className="col-span-2">
            <label className="label">AOI</label>
            <select className="input" value={aoiId || ''} onChange={(e) => setAoiId(Number(e.target.value))}>
              {(aois.data?.aois || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </div>
          <div>
            <label className="label">Start date</label>
            <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
          </div>
          <div>
            <label className="label">End date</label>
            <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
          </div>
          <div>
            <label className="label">Max cloud %</label>
            <input type="number" className="input" value={cloud} min={0} max={100}
              onChange={(e) => setCloud(Number(e.target.value))} />
          </div>
        </div>
        <div className="flex flex-wrap gap-2 mt-3">
          <button className="btn" onClick={runSearch} disabled={!aoiId || searching}>
            {searching ? 'Searching catalogue…' : 'Search catalogue'}
          </button>
          <button className="btn-primary" onClick={runAcquire} disabled={!aoiId || busy}>
            {busy ? 'Acquiring…' : 'Acquire & cache 2 periods'}
          </button>
        </div>

        {searchErr && <div className="mt-3"><ErrorBox error={searchErr} /></div>}
        {job && <div className="mt-3"><JobProgress job={job} label="Sentinel-2 acquisition" /></div>}
        {job?.status === 'completed' && job.result?.observations && (
          <div className="mt-3">
            <table className="table">
              <thead><tr><th>Observation</th><th>Acquired</th><th>Scene</th><th>Cloud</th><th>Pixel</th><th>Status</th></tr></thead>
              <tbody>
                {job.result.observations.map((o) => (
                  <tr key={o.observation_id}>
                    <td className="mono">#{o.observation_id}</td>
                    <td>{fmtDate(o.date)}</td>
                    <td className="mono text-[11px]">{o.item_id}</td>
                    <td className="mono">{o.cloud_cover != null ? `${Number(o.cloud_cover).toFixed(2)}%` : '—'}</td>
                    <td className="mono">{o.pixel_size_m ? `${Number(o.pixel_size_m).toFixed(2)} m` : '—'}</td>
                    <td><span className={o.status === 'cached' ? 'badge-green' : 'badge-red'}>{o.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {search && !searching && (
          <div className="mt-4">
            <div className="text-[12px] text-slate2-300 mb-2">
              {search.available_scenes} scenes in catalogue for this window. Recommended temporal pair:
            </div>
            <div className="grid sm:grid-cols-2 gap-2">
              {search.recommended_pair.map((s) => (
                <div key={s.item_id} className="border border-white/10 rounded p-2.5 bg-ink-700/40">
                  <div className="mono text-[11.5px] text-white">{s.item_id}</div>
                  <div className="hint mt-1">{fmtDate(s.acquired_at)} · cloud {Number(s.cloud_cover).toFixed(2)}%</div>
                </div>
              ))}
            </div>
            <p className="hint mt-2">{search.note}</p>
          </div>
        )}
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card title="Cached observations" className="xl:col-span-2">
          {observations.length ? (
            <table className="table">
              <thead>
                <tr><th>ID</th><th>AOI</th><th>Date</th><th>Scene</th><th>Cloud</th><th>Pixel</th><th>Mode</th><th>Pred.</th></tr>
              </thead>
              <tbody>
                {observations.map((o) => (
                  <tr key={o.id}>
                    <td className="mono">#{o.id}</td>
                    <td className="text-[11.5px] max-w-[150px] truncate">{o.aoi_name}</td>
                    <td>{fmtDate(o.observation_date)}</td>
                    <td className="mono text-[10.5px]">{o.item_id}</td>
                    <td className="mono">{o.cloud_cover_pct != null ? `${Number(o.cloud_cover_pct).toFixed(2)}%` : '—'}</td>
                    <td className="mono">{o.pixel_size_m ? `${Number(o.pixel_size_m).toFixed(2)}m` : '—'}</td>
                    <td><span className={o.status === 'cached' ? 'badge-green' : o.status === 'failed' ? 'badge-red' : 'badge-grey'}>{o.ingest_mode}</span></td>
                    <td className="mono">{o.prediction_count || 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="hint">No observations cached for this AOI yet.</p>}
        </Card>

        <Card title="Processing jobs">
          {jobs.loading && <Loading />}
          {jobs.error && <ErrorBox error={jobs.error} onRetry={jobs.reload} />}
          <ul className="space-y-2 max-h-[420px] overflow-auto">
            {(jobs.data?.jobs || []).map((j) => (
              <li key={j.id} className="border border-white/5 rounded p-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11.5px] font-medium text-slate-200">{j.job_type.replace(/_/g, ' ')}</span>
                  <span className={j.status === 'completed' ? 'badge-green' : j.status === 'failed' ? 'badge-red' : 'badge-blue'}>{j.status}</span>
                </div>
                <div className="hint mt-1">{j.job_ref}</div>
                <div className="hint">{j.progress_pct}% · {j.stage || '—'}</div>
                {j.error_detail && <div className="mono text-[10px] text-red-300 mt-1 max-h-16 overflow-auto">{j.error_detail.slice(0, 200)}</div>}
              </li>
            ))}
          </ul>
          <button className="btn btn-sm mt-2" onClick={jobs.reload}>Refresh</button>
        </Card>
      </div>

      <Card title="About this data">
        <div className="grid md:grid-cols-2 gap-4">
          <div className="space-y-1">
            <Field label="Collection" value="COPERNICUS/S2_SR_HARMONIZED (Sentinel-2 L2A)" />
            <Field label="Bands used" value="B02 Blue · B03 Green · B04 Red · B08 NIR · SCL" />
            <Field label="Access method" value="STAC search + rasterio windowed COG read" />
          </div>
          <div className="space-y-1">
            <Field label="Cloud masking" value="SCL classes 0,1,3,8,9,10,11 excluded" />
            <Field label="Native resolution" value="10 m — cannot resolve individual buildings" />
            <Field label="Licence" value="Copernicus Open Access" />
          </div>
        </div>
        <p className="hint mt-3">
          Last checked: {fmtDateTime(new Date().toISOString())}. Acquisition metadata, item identifiers and
          observation dates are stored per observation so every downstream result is traceable to a scene.
        </p>
      </Card>
    </div>
  )
}
