import { Link } from 'react-router-dom'
import {
  Bar, BarChart, Cell, CartesianGrid, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis
} from 'recharts'
import { endpoints } from '../lib/api'
import { fmtArea, fmtDateTime, prettyType } from '../lib/format'
import { Card, ErrorBox, JobProgress, Kpi, Loading, PageHeader, StatusBadge, useAsync } from '../components/ui'

function Row({ label, value, tone }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5 border-b border-white/5 last:border-0">
      <span className="text-[12px] text-slate2-300">{label}</span>
      <span className={`text-[12.5px] font-semibold tabular-nums ${tone || 'text-white'}`}>{value}</span>
    </div>
  )
}

export default function Dashboard() {
  const metrics = useAsync(() => endpoints.dashboard(), [])
  const mix = useAsync(() => endpoints.landcoverMix(), [])
  const trend = useAsync(() => endpoints.changeTrend(), [])
  const activity = useAsync(() => endpoints.activity(), [])

  const m = metrics.data?.metrics
  const model = metrics.data?.model
  const dataMode = metrics.data?.data_mode

  return (
    <div className="space-y-5">
      <PageHeader
        title="System Dashboard"
        subtitle="Live operational picture for the Mumbai pilot. Every figure is read from the PostGIS database at request time — nothing on this page is hardcoded."
      >
        {dataMode === 'demonstration' && <span className="demo-banner">Demonstration parcel data in use</span>}
      </PageHeader>

      {metrics.error && <ErrorBox error={metrics.error} onRetry={metrics.reload} />}
      {metrics.loading && !m && <Loading label="Reading dashboard metrics…" />}

      {m && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
            <Kpi label="Study AOIs" value={m.total_aois} sub={`${fmtArea((m.study_area_ha || 0) * 10000)} mapped`} />
            <Kpi label="Parcels loaded" value={m.parcels_loaded}
              sub={m.demonstration_parcels ? `${m.demonstration_parcels} demonstration` : 'cadastral source'} />
            <Kpi label="Satellite observations" value={m.satellite_observations}
              sub={`${m.observations_with_pixels} with cached pixels`} />
            <Kpi label="Candidate change regions" value={m.candidate_change_regions}
              sub={`${m.candidate_builtup_change_ha} ha new built-up`} tone="warn" />
            <Kpi label="Candidate discrepancies" value={m.candidate_discrepancies}
              sub={`${m.pending_verification} pending review`} tone="warn" />
            <Kpi label="Verified overlaps" value={m.verified_overlaps}
              sub={`${m.rejected} rejected after review`} tone={m.verified_overlaps ? 'danger' : 'default'} />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
            <Card title="Pipeline state" className="xl:col-span-1">
              <div className="space-y-0.5">
                <Row label="Land-cover predictions" value={m.landcover_predictions} />
                <Row label="Apparent built-up regions" value={m.builtup_regions} />
                <Row label="Evidence records" value={m.evidence_records} />
                <Row label="Reports generated" value={m.reports_generated} />
                <Row label="Open investigations" value={m.open_investigations} tone={m.open_investigations ? 'text-amber-300' : undefined} />
                <Row label="Total overlapped area" value={fmtArea(m.total_overlap_sqm)} />
              </div>
              {model ? (
                <div className="mt-3 pt-3 border-t border-white/5 space-y-1">
                  <div className="text-[10.5px] uppercase tracking-wider text-slate2-400 font-medium">Active model</div>
                  <div className="text-[12.5px] text-white font-medium">{model.version_tag}</div>
                  <div className="hint">
                    {model.algorithm.replace(/_/g, ' ')} · spatial macro-F1{' '}
                    <span className="text-slate2-200 font-semibold">{model.spatial_macro_f1}</span> ·
                    accuracy <span className="text-slate2-200 font-semibold">{model.spatial_accuracy}</span>
                  </div>
                  {model.is_proxy_label && (
                    <div className="text-[10.5px] text-amber-300/90">Metrics are against weak-label proxy data</div>
                  )}
                </div>
              ) : (
                <div className="mt-3 pt-3 border-t border-white/5 hint">
                  No trained model registered. Run <span className="mono">scripts/train_model.py</span>.
                </div>
              )}
              {metrics.data?.observation_period?.earliest && (
                <div className="mt-3 pt-3 border-t border-white/5 hint">
                  Observation window: {metrics.data.observation_period.earliest} → {metrics.data.observation_period.latest}
                </div>
              )}
            </Card>

            <Card title="Land-cover mix (latest prediction per AOI)" className="xl:col-span-2">
              {mix.loading && <Loading />}
              {mix.error && <ErrorBox error={mix.error} onRetry={mix.reload} />}
              {mix.data?.mix?.length ? (
                <>
                  <ResponsiveContainer width="100%" height={188}>
                    <BarChart data={mix.data.mix} margin={{ top: 4, right: 8, bottom: 4, left: 0 }}>
                      <CartesianGrid stroke="#243247" vertical={false} />
                      <XAxis dataKey="name" tick={{ fill: '#8a97ab', fontSize: 10.5 }} interval={0} angle={-12} textAnchor="end" height={44} />
                      <YAxis tick={{ fill: '#8a97ab', fontSize: 10.5 }} unit=" ha" width={60} />
                      <RTooltip
                        contentStyle={{ background: '#111a2b', border: '1px solid rgba(255,255,255,.12)', borderRadius: 6, fontSize: 11.5 }}
                        formatter={(v) => [`${v} ha`, 'Area']} />
                      <Bar dataKey="area_ha" radius={[3, 3, 0, 0]}>
                        {mix.data.mix.map((d) => <Cell key={d.class_id} fill={d.color} />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 mt-2">
                    {mix.data.mix.map((d) => (
                      <span key={d.class_id} className="flex items-center gap-1.5 text-[11px] text-slate2-300">
                        <span className="h-2 w-2 rounded-sm" style={{ background: d.color }} />
                        {d.name} <span className="opacity-60">{d.share_pct}%</span>
                      </span>
                    ))}
                  </div>
                </>
              ) : !mix.loading && (
                <p className="hint">No land-cover predictions yet. Acquire imagery and run classification.</p>
              )}
            </Card>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
            <Card title="Change detection by category" className="xl:col-span-2">
              {trend.loading && <Loading />}
              {trend.error && <ErrorBox error={trend.error} onRetry={trend.reload} />}
              {trend.data?.trend?.length ? (
                <div className="overflow-x-auto">
                  <table className="table">
                    <thead>
                      <tr><th>Category</th><th className="text-right">Regions</th><th className="text-right">Area</th><th className="text-right">Mean confidence</th></tr>
                    </thead>
                    <tbody>
                      {trend.data.trend.map((t) => (
                        <tr key={t.change_type}>
                          <td className="text-slate-200">{prettyType(t.change_type)}</td>
                          <td className="text-right mono">{t.count}</td>
                          <td className="text-right mono">{t.area_ha} ha</td>
                          <td className="text-right mono">{t.mean_confidence}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : !trend.loading && <p className="hint">No change detection has been run yet.</p>}
            </Card>

            <Card title="Latest processing" >
              {metrics.data?.latest_job ? (
                <div className="space-y-3">
                  <JobProgress job={metrics.data.latest_job} />
                  <div className="hint">
                    {metrics.data.latest_job.job_ref} · started {fmtDateTime(metrics.data.latest_job.created_at)}
                  </div>
                  <Link to="/satellite" className="btn btn-sm">View all jobs</Link>
                </div>
              ) : <p className="hint">No processing jobs recorded.</p>}
            </Card>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
            <Card title="Recent verification decisions" className="xl:col-span-2">
              {activity.data?.verifications?.length ? (
                <table className="table">
                  <thead><tr><th>Entity</th><th>Decision</th><th>Reviewer</th><th>When</th></tr></thead>
                  <tbody>
                    {activity.data.verifications.map((v, i) => (
                      <tr key={i}>
                        <td className="mono">{v.entity_type} #{v.entity_id}</td>
                        <td><StatusBadge status={v.decision === 'verified_overlap' ? 'verified_overlap' : v.decision} /></td>
                        <td>{v.reviewer}</td>
                        <td className="hint">{fmtDateTime(v.decided_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <p className="hint">No reviewer decisions recorded yet. Candidates stay unverified until a reviewer acts.</p>}
            </Card>
            <Card title="Recent reports">
              {activity.data?.reports?.length ? (
                <ul className="space-y-2">
                  {activity.data.reports.map((r) => (
                    <li key={r.id} className="text-[12px] flex items-center justify-between gap-2">
                      <span className="mono text-slate2-300 truncate">{r.report_ref}</span>
                      <span className="badge-grey">{r.file_format}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="hint">No reports generated yet.</p>}
              <Link to="/reports" className="btn btn-sm mt-3">Open reports</Link>
            </Card>
          </div>
        </>
      )}
    </div>
  )
}
