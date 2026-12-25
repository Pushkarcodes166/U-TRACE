import { useEffect, useState } from 'react'
import MapView from '../components/MapView'
import { endpoints, pollJob } from '../lib/api'
import { fmtArea, fmtDate, prettyType } from '../lib/format'
import { Card, ErrorBox, Field, JobProgress, Loading, PageHeader, StatusBadge, useAsync } from '../components/ui'

export default function ChangeDetection() {
  const aois = useAsync(() => endpoints.aois(), [])
  const [aoiId, setAoiId] = useState(null)
  const [observations, setObservations] = useState([])
  const [earlier, setEarlier] = useState(null)
  const [later, setLater] = useState(null)
  const [mmu, setMmu] = useState(500)
  const [tol, setTol] = useState(2)
  const [job, setJob] = useState(null)
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState(null)
  const [typeFilter, setTypeFilter] = useState('all')
  const [minConf, setMinConf] = useState(0.3)
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)

  useEffect(() => {
    if (!aoiId && aois.data?.aois?.length) setAoiId(aois.data.aois[0].id)
  }, [aois.data, aoiId])

  const loadResults = () => {
    if (!aoiId) return
    endpoints.changeResults({ aoi_id: aoiId, min_confidence: minConf })
      .then(setResults).catch(() => setResults(null))
  }

  useEffect(() => {
    if (!aoiId) return
    endpoints.observations({ aoi_id: aoiId }).then((d) => {
      const cached = (d.observations || []).filter((o) => o.status === 'cached')
        .sort((a, b) => a.observation_date.localeCompare(b.observation_date))
      setObservations(cached)
      if (cached.length >= 2) { setEarlier(cached[0].id); setLater(cached[cached.length - 1].id) }
    }).catch(() => setObservations([]))
    loadResults()
  }, [aoiId]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { loadResults() }, [minConf]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = async () => {
    setBusy(true); setJob(null)
    try {
      const r = await endpoints.runChange({
        aoi_id: aoiId, earlier_observation_id: earlier, later_observation_id: later,
        min_area_sqm: mmu, tolerance_m: tol
      })
      const final = await pollJob(r.job_id, { onUpdate: setJob })
      setJob(final); loadResults()
    } catch (e) {
      setJob({ status: 'failed', progress_pct: 100, job_type: 'change_detection', error_detail: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const select = async (c) => {
    setSelected(c); setDetail(null)
    try { setDetail(await endpoints.changeDetail(c.id)) } catch { /* keep summary */ }
  }

  const features = (results?.features || []).filter(
    (f) => typeFilter === 'all' || f.change_type === typeFilter
  )
  const aoi = aois.data?.aois?.find((a) => a.id === aoiId)

  return (
    <div className="space-y-4">
      <PageHeader
        title="Change Detection"
        subtitle="Temporal comparison of two classified observations. Candidates are filtered by a minimum mapping unit and a spatial tolerance, and each carries the confidence factors that produced it."
      >
        <select className="input !w-auto" value={aoiId || ''} onChange={(e) => setAoiId(Number(e.target.value))}>
          {(aois.data?.aois || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
      </PageHeader>

      <Card title="Run comparison">
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 items-end">
          <div>
            <label className="label">Earlier observation</label>
            <select className="input" value={earlier || ''} onChange={(e) => setEarlier(Number(e.target.value))}>
              {observations.map((o) => <option key={o.id} value={o.id}>{fmtDate(o.observation_date)} (#{o.id})</option>)}
            </select>
          </div>
          <div>
            <label className="label">Later observation</label>
            <select className="input" value={later || ''} onChange={(e) => setLater(Number(e.target.value))}>
              {observations.map((o) => <option key={o.id} value={o.id}>{fmtDate(o.observation_date)} (#{o.id})</option>)}
            </select>
          </div>
          <div>
            <label className="label">Min mapping unit (m²)</label>
            <input type="number" className="input" value={mmu} onChange={(e) => setMmu(Number(e.target.value))} />
          </div>
          <div>
            <label className="label">Tolerance (m)</label>
            <input type="number" className="input" value={tol} onChange={(e) => setTol(Number(e.target.value))} />
          </div>
          <button className="btn-primary" onClick={run} disabled={!earlier || !later || earlier === later || busy}>
            {busy ? 'Comparing…' : 'Run change detection'}
          </button>
        </div>
        {job && <div className="mt-3"><JobProgress job={job} label="Change detection" /></div>}
        {job?.status === 'completed' && job.result?.change_summary && (
          <div className="mt-3 grid grid-cols-2 md:grid-cols-5 gap-2">
            {Object.entries(job.result.change_summary).map(([t, v]) => (
              <div key={t} className="border border-white/10 rounded p-2">
                <div className="text-[10.5px] text-slate2-400">{prettyType(t)}</div>
                <div className="text-[14px] font-semibold text-white">{v.count}</div>
                <div className="hint">{v.area_ha} ha · conf {v.mean_confidence}</div>
              </div>
            ))}
          </div>
        )}
        {job?.status === 'completed' && (
          <p className="hint mt-2">
            Temporal separation {job.result.temporal_separation_days} days · MMU {job.result.min_mapping_unit_sqm} m² ·
            tolerance {job.result.tolerance_m} m. Only pixels classified confidently on both dates are compared.
          </p>
        )}
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div className="xl:col-span-2">
          <MapView aoi={aoi} changes={features} selectedChangeId={selected?.id}
            onSelectChange={select} height={520} fitTo={aoi?.geometry} />
        </div>
        <div className="space-y-4">
          <Card title="Filter">
            <label className="label">Change type</label>
            <select className="input" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
              <option value="all">All categories</option>
              {Object.entries(results?.aggregate || {}).map(([t]) => (
                <option key={t} value={t}>{prettyType(t)}</option>
              ))}
            </select>
            <label className="label mt-3">Minimum confidence: {minConf.toFixed(2)}</label>
            <input type="range" min={0} max={0.95} step={0.05} value={minConf}
              onChange={(e) => setMinConf(Number(e.target.value))} className="w-full accent-accent" />
            <div className="mt-3 space-y-0.5">
              {Object.entries(results?.aggregate || {}).map(([t, v]) => (
                <div key={t} className="flex justify-between text-[11.5px]">
                  <span className="text-slate2-300">{prettyType(t)}</span>
                  <span className="mono text-slate-200">{v.count} · {v.area_ha} ha</span>
                </div>
              ))}
            </div>
            <p className="hint mt-3">{features.length} polygons shown on the map.</p>
          </Card>

          <Card title="Selected candidate">
            {selected ? (
              <div className="space-y-1">
                <Field label="Type" value={prettyType(selected.change_type)} />
                <Field label="Area" value={fmtArea(selected.area_sqm)} />
                <Field label="Confidence" value={Number(selected.confidence).toFixed(3)} />
                <Field label="Status" value={String(selected.status).replace(/_/g, ' ')} />
                <Field label="Period" value={`${fmtDate(selected.earlier_date)} → ${fmtDate(selected.later_date)}`} />
                {detail?.confidence_factors && (
                  <div className="mt-2">
                    <div className="label">Confidence factors</div>
                    <ul className="text-[11px] space-y-0.5">
                      {Object.entries(detail.confidence_factors).map(([k, v]) => (
                        <li key={k} className="flex justify-between gap-2">
                          <span className="text-slate2-400">{k.replace(/_/g, ' ')}</span>
                          <span className="mono text-slate-200">
                            {typeof v === 'object' ? 'gate applied' : String(v)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {detail?.intersecting_parcels?.length > 0 && (
                  <div className="mt-2">
                    <div className="label">Parcels this candidate crosses</div>
                    <ul className="text-[11px] space-y-0.5">
                      {detail.intersecting_parcels.slice(0, 8).map((p) => (
                        <li key={p.id} className="flex justify-between gap-2">
                          <span className="mono text-slate-200">{p.external_id}{p.is_demonstration ? ' (demo)' : ''}</span>
                          <span className="mono text-slate2-300">{fmtArea(p.overlap_sqm)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            ) : <p className="hint">Click a polygon on the map to inspect it.</p>}
          </Card>
        </div>
      </div>

      <Card title="Candidate register" bodyClass="p-0">
        {results?.features?.length ? (
          <div className="overflow-auto max-h-[440px]">
            <table className="table">
              <thead>
                <tr><th>ID</th><th>Category</th><th className="text-right">Area</th><th className="text-right">Conf.</th>
                  <th>Period</th><th>Status</th><th></th></tr>
              </thead>
              <tbody>
                {features.map((f) => (
                  <tr key={f.id} className={selected?.id === f.id ? 'bg-white/5' : ''}>
                    <td className="mono">#{f.id}</td>
                    <td>{prettyType(f.change_type)}</td>
                    <td className="text-right mono">{fmtArea(f.area_sqm)}</td>
                    <td className="text-right mono">{Number(f.confidence).toFixed(2)}</td>
                    <td className="hint">{fmtDate(f.earlier_date)} → {fmtDate(f.later_date)}</td>
                    <td><StatusBadge status={f.status} /></td>
                    <td><button className="btn btn-sm" onClick={() => select(f)}>Inspect</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="hint p-4">No candidates for this filter. Run change detection or relax the confidence filter.</p>}
      </Card>
    </div>
  )
}
