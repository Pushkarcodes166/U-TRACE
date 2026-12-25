import { useEffect, useState } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip as RTooltip } from 'recharts'
import { endpoints, pollJob } from '../lib/api'
import { CLASS_COLORS, fmtDate, fmtNum } from '../lib/format'
import { Card, ErrorBox, JobProgress, Loading, PageHeader, useAsync } from '../components/ui'

export default function Landcover() {
  const aois = useAsync(() => endpoints.aois(), [])
  const results = useAsync(() => endpoints.landcoverResults(), [])
  const [aoiId, setAoiId] = useState(null)
  const [observations, setObservations] = useState([])
  const [obsId, setObsId] = useState(null)
  const [job, setJob] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!aoiId && aois.data?.aois?.length) setAoiId(aois.data.aois[0].id)
  }, [aois.data, aoiId])

  useEffect(() => {
    if (!aoiId) return
    endpoints.observations({ aoi_id: aoiId }).then((d) => {
      const cached = (d.observations || []).filter((o) => o.status === 'cached')
      setObservations(cached)
      if (cached.length && !obsId) setObsId(cached[0].id)
    }).catch(() => setObservations([]))
  }, [aoiId]) // eslint-disable-line react-hooks/exhaustive-deps

  const classify = async () => {
    setBusy(true); setJob(null)
    try {
      const r = await endpoints.classify({ observation_id: obsId })
      const final = await pollJob(r.job_id, { onUpdate: setJob })
      setJob(final)
      await results.reload()
    } catch (e) {
      setJob({ status: 'failed', progress_pct: 100, job_type: 'landcover_classify', error_detail: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const latest = results.data?.results?.[0]
  const pieData = latest
    ? Object.entries(latest.class_area_ha || {}).map(([k, v]) => ({
      name: results.data.class_legend[k]?.name || k,
      value: Number(v),
      color: CLASS_COLORS[Number(k)]
    }))
    : []

  return (
    <div className="space-y-4">
      <PageHeader
        title="Land Cover & Built-up Detection"
        subtitle="Per-pixel classification with the registered model, then vectorisation of apparent built-up regions. Classes: Built-up (1), Road (2), Railway (3), Vegetation/Open Area (4), Water (5)."
      >
        <select className="input !w-auto" value={aoiId || ''} onChange={(e) => setAoiId(Number(e.target.value))}>
          {(aois.data?.aois || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
      </PageHeader>

      <Card title="Run classification">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[280px] flex-1">
            <label className="label">Observation</label>
            <select className="input" value={obsId || ''} onChange={(e) => setObsId(Number(e.target.value))}>
              {observations.map((o) => (
                <option key={o.id} value={o.id}>#{o.id} · {fmtDate(o.observation_date)} · {o.item_id}</option>
              ))}
              {!observations.length && <option value="">No cached observations — acquire imagery first</option>}
            </select>
          </div>
          <button className="btn-primary" onClick={classify} disabled={!obsId || busy}>
            {busy ? 'Classifying…' : 'Classify observation'}
          </button>
        </div>
        {job && <div className="mt-3"><JobProgress job={job} label="Land-cover classification" /></div>}
        {job?.status === 'completed' && job.result?.class_summary && (
          <div className="mt-3 grid grid-cols-2 md:grid-cols-5 gap-2">
            {Object.entries(job.result.class_summary).map(([k, v]) => (
              <div key={k} className="border border-white/10 rounded p-2">
                <div className="flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-sm" style={{ background: CLASS_COLORS[Number(k)] }} />
                  <span className="text-[11px] text-slate2-300">{v.name}</span>
                </div>
                <div className="text-[13px] font-semibold text-white mt-0.5">{fmtNum(v.area_ha, 1)} ha</div>
                <div className="hint">{v.share_pct}% · conf {v.mean_confidence}</div>
              </div>
            ))}
          </div>
        )}
        {job?.status === 'completed' && (
          <p className="hint mt-3">
            {job.result.builtup_polygons} apparent built-up regions vectorised above the minimum mapping unit
            (500 m²). Output pixel size {Number(job.result.pixel_area_sqm).toFixed(1)} m².
          </p>
        )}
      </Card>

      {results.error && <ErrorBox error={results.error} onRetry={results.reload} />}
      {results.loading && <Loading />}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card title="Latest prediction — class mix" className="xl:col-span-1">
          {pieData.length ? (
            <>
              <ResponsiveContainer width="100%" height={220}>
                <PieChart>
                  <Pie data={pieData} dataKey="value" nameKey="name" innerRadius={48} outerRadius={82} paddingAngle={1}>
                    {pieData.map((d, i) => <Cell key={i} fill={d.color} />)}
                  </Pie>
                  <RTooltip
                    contentStyle={{ background: '#111a2b', border: '1px solid rgba(255,255,255,.12)', borderRadius: 6, fontSize: 11.5 }}
                    formatter={(v, n) => [`${fmtNum(v, 1)} ha`, n]} />
                </PieChart>
              </ResponsiveContainer>
              <ul className="space-y-1 mt-1">
                {pieData.map((d) => (
                  <li key={d.name} className="flex items-center justify-between text-[11.5px]">
                    <span className="flex items-center gap-1.5 text-slate2-300">
                      <span className="h-2 w-2 rounded-sm" style={{ background: d.color }} />{d.name}
                    </span>
                    <span className="mono text-slate-200">{fmtNum(d.value, 1)} ha</span>
                  </li>
                ))}
              </ul>
            </>
          ) : <p className="hint">No predictions yet.</p>}
        </Card>

        <Card title="Prediction history" className="xl:col-span-2">
          {results.data?.results?.length ? (
            <div className="overflow-x-auto">
              <table className="table">
                <thead>
                  <tr><th>ID</th><th>Observation date</th><th>Model</th><th>Grid</th><th>Mean conf.</th><th>Class shares</th></tr>
                </thead>
                <tbody>
                  {results.data.results.map((r) => (
                    <tr key={r.id}>
                      <td className="mono">#{r.id}</td>
                      <td>{fmtDate(r.observation_date)}</td>
                      <td className="mono text-[11px]">{r.model_version || '—'}</td>
                      <td className="mono text-[11px]">{r.raster_width}×{r.raster_height}</td>
                      <td className="mono">{r.mean_confidence}</td>
                      <td>
                        <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 text-[10.5px]">
                          {Object.entries(r.class_shares || {}).map(([n, v]) => (
                            <span key={n} className="text-slate2-300">{n} <span className="text-slate-100 mono">{v}%</span></span>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="hint">No classification results stored yet.</p>}
        </Card>
      </div>

      <Card title="Method and known limitations">
        <ul className="text-[12px] text-slate-300 space-y-1.5 list-disc pl-4">
          <li>Features: B02, B03, B04, B08 plus NDVI, NDWI, NDBI — computed only where both input bands exist.</li>
          <li>Pixels marked cloud/shadow/cirrus by the SCL band are excluded; the valid fraction is recorded per prediction.</li>
          <li>Areas are AOI-clipped and converted with the true output pixel size, never assumed to be 10 m.</li>
          <li><span className="text-amber-300">Road vs Built-up confusion is a real limitation.</span> Road recall is low
            because a 10 m pixel carrying a 12 m street surface also carries the built-up fabric either side.
            Built-up is therefore the class used for change and encroachment analysis.</li>
          <li>Output describes <em>apparent built-up regions</em>. It does not resolve individual buildings.</li>
        </ul>
      </Card>
    </div>
  )
}
