import { useEffect, useState } from 'react'
import { endpoints } from '../lib/api'
import { fmtArea, fmtDateTime, prettyType } from '../lib/format'
import {
  Card, Disclaimer, ErrorBox, Field, Loading, PageHeader, StatusBadge, useAsync
} from '../components/ui'

const DECISIONS = [
  { key: 'verified_overlap', label: 'Verified spatial overlap', tone: 'red' },
  { key: 'pending_review', label: 'Keep in review', tone: 'blue' },
  { key: 'insufficient_data', label: 'Insufficient data', tone: 'grey' },
  { key: 'request_investigation', label: 'Request field investigation', tone: 'amber' },
  { key: 'rejected', label: 'Reject candidate', tone: 'green' }
]

export default function Review() {
  const queue = useAsync(() => endpoints.reviewQueue(), [])
  const history = useAsync(() => endpoints.verificationHistory({}), [])
  const investigations = useAsync(() => endpoints.investigations(), [])
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)
  const [reviewer, setReviewer] = useState('demo.reviewer')
  const [notes, setNotes] = useState('')
  const [decision, setDecision] = useState('pending_review')
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [evidenceTitle, setEvidenceTitle] = useState('')
  const [evidenceNote, setEvidenceNote] = useState('')

  useEffect(() => {
    if (!selected) { setDetail(null); return }
    endpoints.encroachmentDetail(selected.id).then(setDetail).catch(() => setDetail(null))
  }, [selected])

  const submit = async () => {
    if (!selected) return
    setBusy(true); setMsg(null)
    try {
      const r = await endpoints.verify({
        entity_type: 'discrepancy', entity_id: selected.id, decision, reviewer, notes: notes || null
      })
      setMsg({ ok: true, text: `Recorded: ${r.previous_status} → ${r.new_status} by ${r.reviewer}.` })
      setNotes('')
      await queue.reload(); await history.reload()
      if (r) setDetail(await endpoints.encroachmentDetail(selected.id))
    } catch (e) {
      setMsg({ ok: false, text: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const addEvidence = async () => {
    if (!selected || !evidenceTitle.trim()) return
    setBusy(true); setMsg(null)
    try {
      await endpoints.createEvidence({
        evidence_type: 'reviewer_note', title: evidenceTitle,
        description: evidenceNote || null, parcel_id: selected.parcel_id,
        discrepancy_id: selected.id, change_region_id: selected.change_region_id,
        source_key: 'sentinel2_l2a', quality_weight: 0.7, created_by: reviewer
      })
      setEvidenceTitle(''); setEvidenceNote('')
      setMsg({ ok: true, text: 'Evidence recorded.' })
      if (detail) setDetail(await endpoints.encroachmentDetail(selected.id))
    } catch (e) {
      setMsg({ ok: false, text: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  const disc = queue.data?.discrepancies_awaiting_review || []
  const regs = queue.data?.change_regions_awaiting_review || []

  return (
    <div className="space-y-4">
      <PageHeader
        title="Evidence & Verification"
        subtitle="Human-in-the-loop review. Machine candidates stay unverified until a named reviewer records a decision; every decision is appended to an immutable history."
      >
        <button className="btn" onClick={() => { queue.reload(); history.reload(); investigations.reload() }}>Refresh queue</button>
      </PageHeader>

      {queue.error && <ErrorBox error={queue.error} onRetry={queue.reload} />}
      {queue.loading && <Loading label="Reading review queue…" />}

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="kpi"><span className="kpi-label">Discrepancies awaiting review</span><span className="kpi-value text-amber-300">{disc.length}</span></div>
        <div className="kpi"><span className="kpi-label">Change regions unverified</span><span className="kpi-value text-sky-300">{regs.length}</span></div>
        <div className="kpi"><span className="kpi-label">Decisions recorded</span><span className="kpi-value">{history.data?.history?.length ?? 0}</span></div>
        <div className="kpi"><span className="kpi-label">Demo parcels in queue</span><span className="kpi-value">{disc.filter((d) => d.is_demonstration).length}</span></div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-4">
        <Card title={`Review queue (${disc.length})`} className="xl:col-span-2" bodyClass="p-0">
          {disc.length ? (
            <ul className="max-h-[520px] overflow-auto divide-y divide-white/5">
              {disc.map((d) => (
                <li key={d.id}>
                  <button onClick={() => setSelected(d)}
                    className={`w-full text-left px-3 py-2 hover:bg-white/5 ${selected?.id === d.id ? 'bg-white/5 border-l-2 border-accent' : 'border-l-2 border-transparent'}`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="mono text-[12px] text-white">{d.parcel_external_id}</span>
                      <StatusBadge status={d.status} />
                    </div>
                    <div className="hint mt-0.5">{prettyType(d.change_type)} · {fmtArea(d.overlap_area_sqm)} · {d.affected_pct}% affected</div>
                    <div className="flex gap-2 mt-1">
                      {d.is_demonstration && <span className="badge-amber">demo</span>}
                      {d.triage_priority === 'high' && <span className="badge-red">public · high</span>}
                      <span className="badge-grey">conf {Number(d.confidence ?? 0).toFixed(2)}</span>
                      {d.mean_evidence_weight != null && <span className="badge-grey">evidence {d.mean_evidence_weight}</span>}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          ) : <p className="hint p-4">Nothing awaiting review.</p>}
        </Card>

        <div className="xl:col-span-3 space-y-4">
          {!selected ? (
            <Card><p className="hint">Select an item from the queue to inspect the overlap and record a decision.</p></Card>
          ) : (
            <>
              <Card title={`Review · ${selected.parcel_external_id} / result #${selected.id}`}>
                {detail ? (
                  <div className="grid grid-cols-2 gap-x-4">
                    <Field label="Overlap area" value={fmtArea(detail.overlap_area_sqm)} mono />
                    <Field label="Affected" value={`${detail.affected_pct}%`} mono />
                    <Field label="Metric CRS" value={detail.metric_crs} mono />
                    <Field label="Tolerance" value={`${detail.tolerance_m} m`} mono />
                    <Field label="Current status" value={<StatusBadge status={detail.status} />} />
                    <Field label="Change confidence" value={Number(detail.region_confidence ?? 0).toFixed(3)} mono />
                  </div>
                ) : <Loading />}
                {selected.is_demonstration && (
                  <p className="text-[11px] text-amber-300 mt-2">
                    Demonstration parcel — a decision here records workflow state only and makes no claim about real land.
                  </p>
                )}
              </Card>

              <Card title="Record a decision">
                <div className="grid sm:grid-cols-2 gap-3">
                  <div>
                    <label className="label">Reviewer name</label>
                    <input className="input" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
                  </div>
                  <div>
                    <label className="label">Decision</label>
                    <select className="input" value={decision} onChange={(e) => setDecision(e.target.value)}>
                      {DECISIONS.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
                    </select>
                  </div>
                </div>
                <label className="label mt-3">Notes (recorded with the decision)</label>
                <textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
                  placeholder="What was checked, on which imagery, and what still needs field verification" />
                <div className="flex gap-2 mt-3">
                  <button className="btn-primary" onClick={submit} disabled={busy || !reviewer.trim()}>
                    {busy ? 'Recording…' : 'Record decision'}
                  </button>
                </div>
                {msg && <p className={`mt-2 text-[12px] ${msg.ok ? 'text-emerald-300' : 'text-red-300'}`}>{msg.text}</p>}
              </Card>

              <Card title="Attach evidence">
                <label className="label">Evidence title</label>
                <input className="input" value={evidenceTitle} onChange={(e) => setEvidenceTitle(e.target.value)}
                  placeholder="e.g. Overlap geometry inspected on 2025-02-10 composite" />
                <label className="label mt-2">Description</label>
                <textarea className="input" rows={2} value={evidenceNote} onChange={(e) => setEvidenceNote(e.target.value)} />
                <button className="btn mt-2" onClick={addEvidence} disabled={busy || !evidenceTitle.trim()}>Add evidence</button>
              </Card>

              {detail?.verification_history?.length > 0 && (
                <Card title="Decision history">
                  <ul className="space-y-2">
                    {detail.verification_history.map((v, i) => (
                      <li key={i} className="text-[12px] border-b border-white/5 pb-2 last:border-0">
                        <div className="flex items-center gap-2">
                          <StatusBadge status={v.new_status} />
                          <span className="text-slate2-400">{v.reviewer}</span>
                          <span className="hint ml-auto">{fmtDateTime(v.decided_at)}</span>
                        </div>
                        {v.notes && <p className="hint mt-1">{v.notes}</p>}
                      </li>
                    ))}
                  </ul>
                </Card>
              )}

              <Disclaimer>
                A recorded decision changes the review status of a machine candidate. It does not by itself
                establish illegality, ownership or a planning violation; field verification by an authorised
                officer remains the authoritative step.
              </Disclaimer>
            </>
          )}
        </div>
      </div>

      <Card title={`Investigations (${investigations.data?.investigations?.length ?? 0})`} bodyClass="p-0">
        {investigations.data?.investigations?.length ? (
          <div className="overflow-auto max-h-[300px]">
            <table className="table">
              <thead><tr><th>Case</th><th>Parcel</th><th>Title</th><th>Priority</th><th>Status</th><th>Assigned</th></tr></thead>
              <tbody>
                {investigations.data.investigations.map((inv) => (
                  <tr key={inv.id}>
                    <td className="mono">{inv.case_ref}</td>
                    <td className="mono">{inv.parcel_external_id || '—'}</td>
                    <td className="text-[11.5px]">{inv.title}</td>
                    <td><span className={inv.priority === 'high' ? 'badge-red' : 'badge-grey'}>{inv.priority}</span></td>
                    <td><StatusBadge status={inv.status} /></td>
                    <td className="hint">{inv.assigned_to || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="hint p-4">No investigation cases opened yet.</p>}
      </Card>

      <Card title="Verification history (all entities)" bodyClass="p-0">
        {history.data?.history?.length ? (
          <div className="overflow-auto max-h-[360px]">
            <table className="table">
              <thead><tr><th>Entity</th><th>From</th><th>To</th><th>Decision</th><th>Reviewer</th><th>When</th></tr></thead>
              <tbody>
                {history.data.history.map((h) => (
                  <tr key={h.id}>
                    <td className="mono">{h.entity_type} #{h.entity_id}</td>
                    <td className="hint">{h.previous_status || '—'}</td>
                    <td><StatusBadge status={h.new_status} /></td>
                    <td className="text-[11.5px]">{String(h.decision).replace(/_/g, ' ')}</td>
                    <td>{h.reviewer}</td>
                    <td className="hint">{fmtDateTime(h.decided_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="hint p-4">No decisions recorded yet.</p>}
      </Card>
    </div>
  )
}
