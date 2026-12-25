import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import MapView from '../components/MapView'
import { endpoints, pollJob } from '../lib/api'
import { fmtArea, fmtDate, fmtDateTime, prettyType } from '../lib/format'
import {
  Card, Disclaimer, Empty, ErrorBox, Field, JobProgress, Loading, PageHeader, StatusBadge, useAsync
} from '../components/ui'

export default function Parcels() {
  const [params, setParams] = useSearchParams()
  const [q, setQ] = useState(params.get('q') || '')
  const [list, setList] = useState([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [detailErr, setDetailErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [importJob, setImportJob] = useState(null)
  const [analyzeMsg, setAnalyzeMsg] = useState(null)
  const sources = useAsync(() => endpoints.parcelSources(), [])

  const load = useCallback(async () => {
    setLoading(true); setErr(null)
    try {
      const d = q.trim()
        ? await endpoints.searchParcels(q.trim())
        : await endpoints.parcels({ page_size: 200 })
      setList(d.results || d.parcels || [])
    } catch (e) { setErr(e) } finally { setLoading(false) }
  }, [q])

  useEffect(() => { load() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!selectedId) { setDetail(null); return }
    setDetailErr(null)
    endpoints.parcel(selectedId).then(setDetail).catch(setDetailErr)
  }, [selectedId])

  const search = (e) => {
    e?.preventDefault()
    setParams(q ? { q } : {})
    load()
  }

  const generateDemo = async () => {
    setBusy(true); setImportJob(null)
    try {
      const r = await endpoints.importParcels({
        source_key: 'demo_parcels', data_class: 'demonstration', generate_demo: true,
        demo_bbox: [72.8340, 19.0100, 72.8720, 19.0350], rows: 6, cols: 8
      })
      const j = await pollJob(r.job_id, { onUpdate: setImportJob, intervalMs: 1200 })
      setImportJob(j); await load()
    } catch (e) {
      setImportJob({ status: 'failed', progress_pct: 100, job_type: 'parcel_import', error_detail: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const analyze = async () => {
    if (!selectedId) return
    setBusy(true); setAnalyzeMsg(null)
    try {
      const r = await endpoints.analyzeEncroachment({ parcel_id: selectedId, tolerance_m: 2.0 })
      setAnalyzeMsg({ ok: true, r })
      const d = await endpoints.parcel(selectedId)
      setDetail(d)
    } catch (e) {
      setAnalyzeMsg({ ok: false, text: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const geom = detail?.geometry || null
  const focus = { id: detail?.id, geometry: geom, name: detail?.external_id }

  return (
    <div className="space-y-4">
      <PageHeader
        title="Land Parcel Intelligence"
        subtitle="Cadastral parcel catalogue with geometry, identifiers, source provenance and parcel-level spatial analysis. Demonstration geometry is labelled everywhere it appears."
      >
        <button className="btn" onClick={generateDemo} disabled={busy}>
          {busy ? 'Working…' : 'Load demonstration parcels'}
        </button>
      </PageHeader>

      {importJob && <JobProgress job={importJob} label="Parcel import" />}

      <Card title="Search parcels">
        <form onSubmit={search} className="flex flex-wrap gap-2 items-end">
          <div className="flex-1 min-w-[260px]">
            <label className="label">Parcel ID · survey no · CTS no · plot no · village · taluka · district</label>
            <input className="input" value={q} onChange={(e) => setQ(e.target.value)}
              placeholder="e.g. D036/1, CTS-D036, DEMO-0036, Demonstration Village" />
          </div>
          <button className="btn-primary" type="submit">Search</button>
          <button className="btn" type="button" onClick={() => { setQ(''); setParams({}); setTimeout(load, 0) }}>Reset</button>
        </form>
        <p className="hint mt-2">
          {sources.data?.sources?.length
            ? `${sources.data.sources.length} registered parcel sources. `
            : ''}
          Authoritative Mumbai cadastral data has not been obtained — searches only return what is actually loaded.
        </p>
      </Card>

      {err && <ErrorBox error={err} onRetry={load} />}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card title={`Parcel list (${list.length})`} className="xl:col-span-1" bodyClass="p-0">
          {loading ? <div className="p-4"><Loading /></div> : list.length === 0 ? (
            <Empty title="No parcels found"
              hint="Load the demonstration parcel grid, or search a different identifier."
              action={<button className="btn btn-sm" onClick={generateDemo}>Load demonstration parcels</button>} />
          ) : (
            <ul className="max-h-[560px] overflow-auto divide-y divide-white/5">
              {list.map((p) => (
                <li key={p.id}>
                  <button onClick={() => setSelectedId(p.id)}
                    className={`w-full text-left px-3 py-2 hover:bg-white/5 ${selectedId === p.id ? 'bg-white/5 border-l-2 border-accent' : 'border-l-2 border-transparent'}`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="mono text-[12px] text-white">{p.external_id}</span>
                      <span className="text-[11px] text-slate2-400">{fmtArea(p.area_sqm)}</span>
                    </div>
                    <div className="hint truncate">
                      {p.village || '—'}{p.locality ? ` · ${p.locality}` : ''}
                    </div>
                    <div className="flex gap-1.5 mt-1">
                      {p.is_demonstration && <span className="badge-amber">demo</span>}
                      <StatusBadge status={p.verification_status} />
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="xl:col-span-2 space-y-4">
          {detailErr && <ErrorBox error={detailErr} />}
          {!selectedId && (
            <Card><Empty title="Select a parcel" hint="Choose a parcel from the list to see its boundary, metadata and discrepancy history." /></Card>
          )}
          {selectedId && !detail && !detailErr && <Card><Loading label="Loading parcel…" /></Card>}

          {detail && (
            <>
              <MapView parcels={list} selectedParcelId={detail.id} fitTo={geom}
                aoi={focus} height={340} showBasemapSwitch={false} />

              <div className="grid sm:grid-cols-2 gap-4">
                <Card title="Identification">
                  <Field label="Parcel ID" value={detail.external_id} mono />
                  <Field label="District / Taluka / Village"
                    value={[detail.district, detail.taluka, detail.village].filter(Boolean).join(' / ') || '—'} />
                  <Field label="Locality" value={detail.locality} />
                  <Field label="Category (as sourced)" value={detail.parcel_category} />
                  <Field label="Geometry quality" value={detail.geometry_quality} />
                  <Field label="Verification status" value={<StatusBadge status={detail.verification_status} />} />
                </Card>
                <Card title="Measurement">
                  <Field label="Computed area (EPSG:32643)" value={fmtArea(detail.occupied_area_sqm)} mono />
                  <Field label="Stored area" value={fmtArea(detail.area_sqm)} mono />
                  <Field label="Source" value={`${detail.source_name} (${detail.data_class})`} />
                  <Field label="Authority" value={detail.authority} />
                  <Field label="Licence" value={detail.license} />
                  <Field label="Imported" value={fmtDateTime(detail.imported_at)} />
                </Card>
              </div>

              <Card title="Identifiers from source records">
                {detail.identifiers?.length ? (
                  <table className="table">
                    <thead><tr><th>Type</th><th>Value</th><th>Primary</th><th>Source field</th></tr></thead>
                    <tbody>
                      {detail.identifiers.map((i, k) => (
                        <tr key={k}>
                          <td>{i.id_type.replace(/_/g, ' ')}</td>
                          <td className="mono text-slate-100">{i.id_value}</td>
                          <td>{i.is_primary ? 'yes' : 'no'}</td>
                          <td className="hint">{i.source_field || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : <p className="hint">No identifiers present in the source record. U-TRACE does not invent missing identifiers.</p>}
              </Card>

              {detail.is_demonstration && (
                <Disclaimer>
                  <strong className="text-amber-300">Demonstration parcel.</strong> The geometry is synthetic, generated
                  by subdividing a real analysis window. Areas and overlaps are genuinely computed, but this is not a BMC
                  cadastral parcel and nothing here is a statement about a real property.
                </Disclaimer>
              )}

              <Card title="Parcel-level spatial analysis"
                right={<button className="btn-primary btn-sm" onClick={analyze} disabled={busy}>
                  {busy ? 'Analysing…' : 'Run overlap analysis'}
                </button>}>
                {analyzeMsg?.ok ? (
                  <>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mb-3">
                      <div className="border border-white/10 rounded p-2">
                        <div className="kpi-label">Intersecting candidates</div>
                        <div className="text-[15px] font-semibold text-white">{analyzeMsg.r.intersecting_regions}</div>
                      </div>
                      <div className="border border-white/10 rounded p-2">
                        <div className="kpi-label">Total overlap</div>
                        <div className="text-[15px] font-semibold text-white">{fmtArea(analyzeMsg.r.total_overlap_sqm)}</div>
                      </div>
                      <div className="border border-white/10 rounded p-2">
                        <div className="kpi-label">Metric CRS</div>
                        <div className="text-[13px] font-semibold text-white mono">{analyzeMsg.r.metric_crs}</div>
                      </div>
                      <div className="border border-white/10 rounded p-2">
                        <div className="kpi-label">Tolerance</div>
                        <div className="text-[13px] font-semibold text-white mono">{analyzeMsg.r.tolerance_m} m</div>
                      </div>
                    </div>
                    {analyzeMsg.r.results.length === 0 && (
                      <p className="hint">No new-development candidate intersects this parcel.</p>
                    )}
                  </>
                ) : analyzeMsg && !analyzeMsg.ok ? (
                  <p className="text-[12px] text-red-300 mb-2">{analyzeMsg.text}</p>
                ) : null}

                {detail.discrepancies?.length ? (
                  <div className="overflow-x-auto">
                    <table className="table">
                      <thead>
                        <tr><th>Region</th><th>Category</th><th className="text-right">Overlap</th>
                          <th className="text-right">Affected</th><th className="text-right">Tol.</th><th>Status</th></tr>
                      </thead>
                      <tbody>
                        {detail.discrepancies.map((d) => (
                          <tr key={d.id}>
                            <td className="mono">#{d.change_region_id}</td>
                            <td>{prettyType(d.change_type)}</td>
                            <td className="text-right mono">{fmtArea(d.overlap_area_sqm)}</td>
                            <td className="text-right mono">{d.affected_pct}%</td>
                            <td className="text-right mono">{d.tolerance_m}m</td>
                            <td><StatusBadge status={d.status} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : <p className="hint">No discrepancy analysis recorded for this parcel yet.</p>}
              </Card>

              <div className="grid sm:grid-cols-2 gap-4">
                <Card title="Evidence records">
                  {detail.evidence?.length ? (
                    <ul className="space-y-2 max-h-64 overflow-auto">
                      {detail.evidence.map((e) => (
                        <li key={e.id} className="border border-white/5 rounded p-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[12px] text-white">{e.title}</span>
                            <span className="badge-grey">{e.evidence_type.replace(/_/g, ' ')}</span>
                          </div>
                          {e.description && <p className="hint mt-1">{e.description}</p>}
                          <div className="hint mt-1">weight {e.quality_weight} · {fmtDateTime(e.created_at)}</div>
                        </li>
                      ))}
                    </ul>
                  ) : <p className="hint">No evidence attached.</p>}
                </Card>
                <Card title="Verification history">
                  {detail.verification_history?.length ? (
                    <ul className="space-y-2">
                      {detail.verification_history.map((v, i) => (
                        <li key={i} className="text-[12px]">
                          <StatusBadge status={v.new_status} />
                          <div className="hint mt-1">{v.reviewer} · {fmtDateTime(v.decided_at)}</div>
                          {v.notes && <div className="hint">{v.notes}</div>}
                        </li>
                      ))}
                    </ul>
                  ) : <p className="hint">No reviewer decision recorded. This parcel is unverified.</p>}
                </Card>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
