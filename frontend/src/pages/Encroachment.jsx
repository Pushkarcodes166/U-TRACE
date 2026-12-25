import { useEffect, useState } from 'react'
import MapView from '../components/MapView'
import { endpoints } from '../lib/api'
import { fmtArea, fmtDate, fmtDateTime, prettyType } from '../lib/format'
import {
  Card, Disclaimer, ErrorBox, Field, Loading, PageHeader, StatusBadge, useAsync
} from '../components/ui'

export default function Encroachment() {
  const results = useAsync(() => endpoints.encroachmentResults(), [])
  const spillovers = useAsync(() => endpoints.encroachmentSpillovers(), [])
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [detailErr, setDetailErr] = useState(null)
  const [statusFilter, setStatusFilter] = useState('all')
  const [triageBusy, setTriageBusy] = useState(false)
  const [triageMsg, setTriageMsg] = useState(null)

  useEffect(() => {
    if (!selectedId) { setDetail(null); return }
    setDetailErr(null)
    endpoints.encroachmentDetail(selectedId).then(setDetail).catch(setDetailErr)
  }, [selectedId])

  const rows = (results.data?.results || []).filter(
    (r) => statusFilter === 'all' || r.status === statusFilter
  )
  const totals = results.data?.totals
  const spilloverList = spillovers.data?.spillovers || []

  const runPublicTriage = async () => {
    setTriageBusy(true); setTriageMsg(null)
    try {
      const res = await endpoints.triagePublicLand({})
      setTriageMsg({ ok: true, res })
      await results.reload()
      await spillovers.reload()
    } catch (e) {
      setTriageMsg({ ok: false, text: e.friendly || e.message })
    } finally { setTriageBusy(false) }
  }

  const parcelLayer = detail?.parcel_geometry
    ? [{ id: detail.parcel_id, external_id: detail.parcel_external_id, geometry: detail.parcel_geometry, is_demonstration: detail.is_demonstration, area_sqm: detail.parcel_area_sqm }]
    : []
  const changes = detail?.overlap_geometry
    ? [] : []

  return (
    <div className="space-y-4">
      <PageHeader
        title="Encroachment Analysis"
        subtitle="Parcel × change-region intersections computed in PostGIS. Every figure carries its metric CRS, tolerance and provenance. Overlap is a candidate, not a legal finding."
      >
        <select className="input !w-auto" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
          <option value="all">All statuses</option>
          <option value="potential_discrepancy">Potential discrepancy</option>
          <option value="pending_review">Pending review</option>
          <option value="verified_overlap">Verified overlap</option>
          <option value="insufficient_data">Insufficient data</option>
          <option value="rejected">Rejected</option>
        </select>
        <button className="btn" onClick={runPublicTriage} disabled={triageBusy}>
          {triageBusy ? 'Triaging…' : 'Triage public land'}
        </button>
        <button className="btn" onClick={() => { results.reload(); spillovers.reload() }}>Refresh</button>
      </PageHeader>

      {triageMsg && (
        <div className={`card p-3 text-[12px] ${triageMsg.ok ? 'border-emerald-500/30 text-emerald-200' : 'border-red-500/30 text-red-200'}`}>
          {triageMsg.ok
            ? `Public-land triage complete: ${triageMsg.res.parcels_analysed} public parcel(s) analysed, ${triageMsg.res.discrepancies_recorded} overlap(s), ${triageMsg.res.high_priority_investigations?.length || 0} high-priority investigation(s) opened.`
            : triageMsg.text}
        </div>
      )}

      {totals && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          <div className="kpi"><span className="kpi-label">Analysis results</span><span className="kpi-value">{totals.count}</span></div>
          <div className="kpi"><span className="kpi-label">Total overlap</span><span className="kpi-value">{fmtArea(totals.total_overlap_sqm)}</span></div>
          <div className="kpi"><span className="kpi-label">Potential</span><span className="kpi-value text-amber-300">{totals.potential_discrepancies}</span></div>
          <div className="kpi"><span className="kpi-label">Pending review</span><span className="kpi-value text-sky-300">{totals.pending_review}</span></div>
          <div className="kpi"><span className="kpi-label">Verified overlaps</span><span className="kpi-value text-red-300">{totals.verified_overlaps}</span></div>
        </div>
      )}

      {results.error && <ErrorBox error={results.error} onRetry={results.reload} />}
      {results.loading && <Loading />}

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-4">
        <Card title={`Results (${rows.length})`} className="xl:col-span-3" bodyClass="p-0">
          {rows.length ? (
            <div className="overflow-auto max-h-[540px]">
              <table className="table">
                <thead>
                  <tr><th>Parcel</th><th>Category</th><th className="text-right">Overlap</th>
                    <th className="text-right">Affected</th><th>Status</th><th></th></tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className={selectedId === r.id ? 'bg-white/5' : ''}>
                      <td>
                        <span className="mono text-slate-100">{r.parcel_external_id}</span>
                        {r.is_demonstration && <span className="badge-amber ml-1.5">demo</span>}
                        {r.triage_priority === 'high' && <span className="badge-red ml-1.5">public · high</span>}
                      </td>
                      <td className="text-[11.5px]">{prettyType(r.change_type)}</td>
                      <td className="text-right mono">{fmtArea(r.overlap_area_sqm)}</td>
                      <td className="text-right mono">{r.affected_pct}%</td>
                      <td><StatusBadge status={r.status} /></td>
                      <td><button className="btn btn-sm" onClick={() => setSelectedId(r.id)}>Open</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="hint p-4">No analysis results. Open a parcel in Land Parcel Intelligence and run overlap analysis.</p>}
        </Card>

        <div className="xl:col-span-2 space-y-4">
          {detailErr && <ErrorBox error={detailErr} />}
          {!selectedId && <Card><p className="hint">Select a result to inspect the overlap geometry, provenance and evidence.</p></Card>}
          {selectedId && !detail && !detailErr && <Card><Loading /></Card>}

          {detail && (
            <>
              <Card title={`Result #${detail.id} · ${detail.parcel_external_id}`}>
                <Field label="Analysis type" value={String(detail.analysis_type).replace(/_/g, ' ')} />
                <Field label="Category" value={prettyType(detail.change_type)} />
                {detail.parcel_category && (
                  <Field
                    label="Parcel class"
                    value={
                      <span>
                        {prettyType(detail.parcel_category)}
                        {detail.is_public_land && <span className="badge-red ml-1.5">public land</span>}
                      </span>
                    }
                  />
                )}
                <Field label="Status" value={<StatusBadge status={detail.status} />} />
                <div className="grid grid-cols-2 gap-x-3">
                  <Field label="Parcel area" value={fmtArea(detail.parcel_area_sqm)} mono />
                  <Field label="Overlap area" value={fmtArea(detail.overlap_area_sqm)} mono />
                  <Field label="Affected" value={`${detail.affected_pct}%`} mono />
                  <Field label="Beyond tolerance" value={fmtArea(detail.beyond_tolerance_sqm)} mono />
                  <Field label="Metric CRS" value={detail.metric_crs} mono />
                  <Field label="Tolerance" value={`${detail.tolerance_m} m`} mono />
                  {detail.provenance?.boundary_distance_m != null && (
                    <Field label="Boundary distance" value={`${detail.provenance.boundary_distance_m} m`} mono />
                  )}
                  {detail.provenance?.boundary_crossing_length_m != null && (
                    <Field label="Boundary crossing" value={`${detail.provenance.boundary_crossing_length_m} m`} mono />
                  )}
                </div>
                {detail.is_demonstration && <span className="demo-banner inline-block mt-2">Demonstration parcel</span>}
              </Card>

              {detail.parcel_geometry && (
                <MapView parcels={parcelLayer} aoi={null} overlapGeo={detail.overlap_geometry}
                  height={300} showBasemapSwitch={false} fitTo={detail.parcel_geometry} changes={changes} />
              )}

              <Card title="Provenance">
                <Field label="Method" value={detail.method} />
                {detail.provenance && (
                  <div className="mt-2">
                    <div className="label">Recorded parameters</div>
                    <ul className="text-[11px] space-y-0.5">
                      {Object.entries(detail.provenance).map(([k, v]) => (
                        <li key={k} className="flex justify-between gap-2">
                          <span className="text-slate2-400">{k.replace(/_/g, ' ')}</span>
                          <span className="mono text-slate-200 max-w-[60%] text-right break-words">
                            {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <Field label="Created" value={fmtDateTime(detail.created_at)} />
              </Card>

              <Card title="Evidence attached">
                {detail.evidence?.length ? (
                  <ul className="space-y-2">
                    {detail.evidence.map((e) => (
                      <li key={e.id} className="border border-white/5 rounded p-2">
                        <div className="text-[12px] text-white">{e.title}</div>
                        <div className="hint mt-0.5">{e.description}</div>
                        <div className="hint mt-1">{e.evidence_type.replace(/_/g, ' ')} · weight {e.quality_weight}</div>
                      </li>
                    ))}
                  </ul>
                ) : <p className="hint">No evidence attached yet. Add a reviewer note from the Evidence & Verification page.</p>}
              </Card>

              <Disclaimer>{detail.disclaimer}</Disclaimer>
            </>
          )}
        </div>
      </div>

      <Card
        title={`Cross-parcel spillovers (${spilloverList.length})`}
        subtitle="Candidate change regions straddling two or more adjacent parcels (boundary or neighbour spillover)."
        bodyClass="p-0"
      >
        {spillovers.loading ? <div className="p-4"><Loading /></div> : spilloverList.length ? (
          <div className="overflow-auto max-h-[360px]">
            <table className="table">
              <thead>
                <tr>
                  <th>Region</th>
                  <th>Category</th>
                  <th className="text-right">Parcels</th>
                  <th className="text-right">Total overlap</th>
                  <th>Straddled parcels</th>
                  <th>Priority</th>
                </tr>
              </thead>
              <tbody>
                {spilloverList.map((s) => (
                  <tr key={s.change_region_id}>
                    <td className="mono">#{s.change_region_id}</td>
                    <td className="text-[11.5px]">{prettyType(s.change_type)}</td>
                    <td className="text-right mono">{s.parcel_count}</td>
                    <td className="text-right mono">{fmtArea(s.total_parcel_overlap_sqm)}</td>
                    <td>
                      <div className="flex flex-wrap gap-1">
                        {s.parcels.map((p) => (
                          <span key={p.parcel_id} className={p.is_public_land ? 'badge-red' : 'badge-grey'}>
                            {p.external_id} ({fmtArea(p.overlap_area_sqm)})
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <span className={s.triage_priority === 'high' ? 'badge-red' : 'badge-grey'}>
                        {s.triage_priority}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="hint p-4">No multi-parcel spillovers detected across loaded parcels.</p>}
      </Card>
    </div>
  )
}
