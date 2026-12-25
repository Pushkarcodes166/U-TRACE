import { useState } from 'react'
import { endpoints } from '../lib/api'
import { fmtDateTime } from '../lib/format'
import { Card, Disclaimer, ErrorBox, Field, Loading, PageHeader, useAsync } from '../components/ui'

export default function Reports() {
  const reports = useAsync(() => endpoints.reports(), [])
  const parcels = useAsync(() => endpoints.parcels({ page_size: 200 }), [])
  const aois = useAsync(() => endpoints.aois(), [])
  const [parcelId, setParcelId] = useState('')
  const [aoiId, setAoiId] = useState('')
  const [fmt, setFmt] = useState('pdf')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [last, setLast] = useState(null)

  const generate = async (preset) => {
    const body = preset || (parcelId
      ? { report_type: 'parcel', parcel_id: Number(parcelId), file_format: fmt, generated_by: 'demo.analyst' }
      : { report_type: 'aoi', aoi_id: aoiId ? Number(aoiId) : undefined, file_format: fmt === 'pdf' ? 'csv' : fmt, generated_by: 'demo.analyst' })
    setBusy(true); setMsg(null); setLast(null)
    try {
      const r = await endpoints.generateReport(body)
      setLast(r)
      setMsg({ ok: true, text: `Generated ${r.report_ref} (${(r.file_size / 1024).toFixed(1)} KB).` })
      await reports.reload()
    } catch (e) {
      setMsg({ ok: false, text: e.friendly || e.message })
    } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title="Reports"
        subtitle="Parcel-level PDF dossiers and CSV registers. Every report separates machine-derived findings from human-verified findings and carries its data provenance."
      />
      <Disclaimer>
        Reports are analytical documents. They state data source, observation dates, methodology, tolerance
        and limitations, and they explicitly record whether a human has verified the result.
      </Disclaimer>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card title="Generate a parcel report" className="xl:col-span-2">
          <div className="grid sm:grid-cols-3 gap-3 items-end">
            <div className="sm:col-span-2">
              <label className="label">Parcel</label>
              <select className="input" value={parcelId} onChange={(e) => setParcelId(e.target.value)}>
                <option value="">Select a parcel…</option>
                {(parcels.data?.parcels || []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.external_id}{p.is_demonstration ? ' (demo)' : ''} · {p.village || '—'}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="label">Format</label>
              <select className="input" value={fmt} onChange={(e) => setFmt(e.target.value)}>
                <option value="pdf">PDF dossier</option>
                <option value="csv">CSV register</option>
              </select>
            </div>
          </div>
          <div className="flex flex-wrap gap-2 mt-3">
            <button className="btn-primary" onClick={() => generate()} disabled={busy || !parcelId}>
              {busy ? 'Generating…' : 'Generate parcel report'}
            </button>
            <button className="btn" onClick={() => generate({ report_type: 'system', file_format: 'csv', generated_by: 'demo.analyst' })}
              disabled={busy}>
              Export discrepancy register (CSV)
            </button>
          </div>
          {msg && <p className={`mt-3 text-[12px] ${msg.ok ? 'text-emerald-300' : 'text-red-300'}`}>{msg.text}</p>}
          {last && (
            <div className="mt-3 border border-white/10 rounded p-3">
              <Field label="Reference" value={last.report_ref} mono />
              <Field label="Size" value={`${(last.file_size / 1024).toFixed(1)} KB`} />
              {last.summary && Object.keys(last.summary).length > 0 && (
                <div className="mt-1">
                  <div className="label">Contents</div>
                  <ul className="text-[11px] space-y-0.5">
                    {Object.entries(last.summary).map(([k, v]) => (
                      <li key={k} className="flex justify-between gap-2">
                        <span className="text-slate2-400">{k.replace(/_/g, ' ')}</span>
                        <span className="mono text-slate-200">{String(v)}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <a className="btn-primary btn-sm mt-2 inline-flex" href={last.download_url} target="_blank" rel="noreferrer">
                Download
              </a>
            </div>
          )}
        </Card>

        <Card title="AOI export">
          <label className="label">AOI</label>
          <select className="input" value={aoiId} onChange={(e) => setAoiId(e.target.value)}>
            <option value="">All AOIs</option>
            {(aois.data?.aois || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          <button className="btn mt-3" disabled={busy}
            onClick={() => generate({ report_type: 'aoi', aoi_id: aoiId ? Number(aoiId) : undefined, file_format: 'csv', generated_by: 'demo.analyst' })}>
            Generate AOI discrepancy CSV
          </button>
          <p className="hint mt-3">
            The CSV register lists every parcel with its overlap figures, and includes parcels that were never
            analysed so the register is complete rather than only the positive findings.
          </p>
        </Card>
      </div>

      <Card title="Generated reports" bodyClass="p-0">
        {reports.loading && <div className="p-4"><Loading /></div>}
        {reports.error && <div className="p-4"><ErrorBox error={reports.error} onRetry={reports.reload} /></div>}
        {reports.data?.reports?.length ? (
          <div className="overflow-auto max-h-[440px]">
            <table className="table">
              <thead>
                <tr><th>Reference</th><th>Type</th><th>Format</th><th className="text-right">Size</th>
                  <th>Generated by</th><th>When</th><th></th></tr>
              </thead>
              <tbody>
                {reports.data.reports.map((r) => (
                  <tr key={r.id}>
                    <td className="mono text-[11px]">{r.report_ref}</td>
                    <td>{r.report_type}{r.parcel_id ? ` #${r.parcel_id}` : ''}</td>
                    <td><span className="badge-grey">{r.file_format}</span></td>
                    <td className="text-right mono">{r.file_size ? `${(r.file_size / 1024).toFixed(1)} KB` : '—'}</td>
                    <td>{r.generated_by}</td>
                    <td className="hint">{fmtDateTime(r.created_at)}</td>
                    <td><a className="btn btn-sm" href={`/api/reports/${r.id}/download`} target="_blank" rel="noreferrer">Download</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (!reports.loading && <p className="hint p-4">No reports generated yet.</p>)}
      </Card>
    </div>
  )
}
