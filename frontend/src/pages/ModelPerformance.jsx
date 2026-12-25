import {
  Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip as RTooltip, XAxis, YAxis
} from 'recharts'
import { endpoints } from '../lib/api'
import { Card, Disclaimer, ErrorBox, Field, Loading, PageHeader, useAsync } from '../components/ui'

const ALGO_LABEL = {
  random_forest: 'Random Forest', gradient_boosting: 'Gradient Boosting',
  svm_rbf: 'SVM (RBF)', decision_tree: 'Decision Tree', knn: 'KNN'
}

export default function ModelPerformance() {
  const perf = useAsync(() => endpoints.modelPerformance(), [])
  const models = useAsync(() => endpoints.models(), [])
  const p = perf.data

  if (perf.loading && !p) return <Loading label="Loading model evaluation…" />
  if (perf.error) {
    return (
      <div className="space-y-4">
        <PageHeader title="Model Performance" />
        <ErrorBox error={perf.error} onRetry={perf.reload} />
        <Card title="Why this page may be empty">
          <p className="hint">
            No trained model artifact was found. Train one with
            <span className="mono"> python scripts/train_model.py &lt;version_tag&gt;</span>.
          </p>
        </Card>
      </div>
    )
  }

  const cmp = Object.entries(p.candidate_comparison || {})
    .filter(([, v]) => v.macro_f1 !== undefined)
    .map(([k, v]) => ({ name: ALGO_LABEL[k] || k, macro_f1: v.macro_f1, accuracy: v.accuracy }))
    .sort((a, b) => b.macro_f1 - a.macro_f1)

  const hold = p.spatial_holdout_metrics || {}
  const train = p.training_metrics || {}
  const perClass = Object.entries(hold.per_class || {})
  const best = cmp[0]?.name

  return (
    <div className="space-y-4">
      <PageHeader
        title="Model Performance"
        subtitle="Measured evaluation of the registered land-cover model. Splits are spatial — entire training areas are held out, so neighbouring pixels never straddle the split."
      >
        <span className="badge-amber">Weak-label proxy validation</span>
      </PageHeader>

      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        <div className="kpi"><span className="kpi-label">Version</span><span className="text-[15px] font-semibold text-white mono">{p.version_tag}</span></div>
        <div className="kpi"><span className="kpi-label">Algorithm</span><span className="text-[15px] font-semibold text-white">{ALGO_LABEL[p.algorithm] || p.algorithm}</span></div>
        <div className="kpi"><span className="kpi-label">Spatial accuracy</span><span className="kpi-value text-emerald-300">{hold.accuracy}</span></div>
        <div className="kpi"><span className="kpi-label">Macro F1</span><span className="kpi-value text-emerald-300">{hold.macro_f1}</span></div>
        <div className="kpi"><span className="kpi-label">Cohen's κ</span><span className="kpi-value">{hold.cohen_kappa}</span></div>
        <div className="kpi"><span className="kpi-label">Train / val rows</span><span className="text-[15px] font-semibold text-white mono">{p.training_rows} / {p.validation_rows}</span></div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Card title="Algorithm comparison (spatial holdout macro-F1)">
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={cmp} layout="vertical" margin={{ left: 16, right: 16 }}>
              <CartesianGrid stroke="#243247" horizontal={false} />
              <XAxis type="number" domain={[0, 1]} tick={{ fill: '#8a97ab', fontSize: 10.5 }} />
              <YAxis type="category" dataKey="name" width={116} tick={{ fill: '#aab6c8', fontSize: 10.5 }} />
              <RTooltip contentStyle={{ background: '#111a2b', border: '1px solid rgba(255,255,255,.12)', borderRadius: 6, fontSize: 11.5 }} />
              <Bar dataKey="macro_f1" radius={[0, 3, 3, 0]}>
                {cmp.map((d, i) => <Cell key={i} fill={d.name === best ? '#e05514' : '#3b4d68'} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <p className="hint mt-2">
            The shipped model is the highest macro-F1 on held-out spatial groups; ties are broken by accuracy.
          </p>
        </Card>

        <Card title="Per-class performance (spatial holdout)">
          <table className="table">
            <thead><tr><th>Class</th><th className="text-right">Precision</th><th className="text-right">Recall</th><th className="text-right">F1</th><th className="text-right">Support</th></tr></thead>
            <tbody>
              {perClass.map(([k, v]) => (
                <tr key={k}>
                  <td>{v.name}</td>
                  <td className="text-right mono">{v.precision}</td>
                  <td className="text-right mono">{v.recall}</td>
                  <td className={`text-right mono ${v.f1 < 0.4 ? 'text-amber-300' : ''}`}>{v.f1}</td>
                  <td className="text-right mono">{v.support}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint mt-2">
            Low scores are shown as they are, not hidden. <strong>Railway is the failed class</strong>: a rail
            corridor is narrow, linear and almost entirely enclosed by built-up fabric, so at 10 m the pixel is
            dominated by the surrounding roofscape and only 197 training samples exist. Road survives because
            arterial carriageways are wider than a pixel. All change and encroachment analysis therefore rests on
            Built-up alone.
          </p>
        </Card>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <Card title="Training vs holdout">
          <div className="space-y-0.5">
            <Field label="Train macro-F1" value={train.macro_f1} mono />
            <Field label="Holdout macro-F1" value={hold.macro_f1} mono />
            <Field label="Train accuracy" value={train.accuracy} mono />
            <Field label="Holdout accuracy" value={hold.accuracy} mono />
            <Field label="Overfit gap (macro-F1)" value={
              train.macro_f1 && hold.macro_f1 ? (train.macro_f1 - hold.macro_f1).toFixed(4) : '—'} mono />
          </div>
          <p className="hint mt-2">The gap is reported because a shrinking gap is the evidence that matters, not a single headline number.</p>
        </Card>

        <Card title="Feature importance">
          {p.feature_importance ? (
            <ul className="space-y-1.5">
              {Object.entries(p.feature_importance).sort((a, b) => b[1] - a[1]).map(([f, v]) => (
                <li key={f}>
                  <div className="flex justify-between text-[11.5px]">
                    <span className="mono text-slate-200">{f}</span>
                    <span className="mono text-slate2-300">{v.toFixed(4)}</span>
                  </div>
                  <div className="h-1 bg-white/10 rounded mt-0.5">
                    <div className="h-full bg-teal rounded" style={{ width: `${Math.min(100, v * 300)}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : <p className="hint">Not available for this algorithm.</p>}
        </Card>

        <Card title="Dataset quality audit">
          {p.dataset_quality ? (
            <>
              <div className="space-y-0.5">
                <Field label="Rows" value={p.dataset_quality.rows} mono />
                <Field label="Spatial groups" value={(p.dataset_quality.spatial_groups || []).join(', ')} mono />
                <Field label="Duplicate coordinates" value={p.dataset_quality.duplicate_coordinates ?? '—'} mono />
              </div>
              <div className="mt-2">
                <div className="label">Class counts</div>
                <ul className="text-[11px] space-y-0.5">
                  {Object.entries(p.dataset_quality.class_counts || {}).map(([k, v]) => (
                    <li key={k} className="flex justify-between"><span className="text-slate2-400">{k}</span><span className="mono text-slate-200">{v}</span></li>
                  ))}
                </ul>
              </div>
              {p.dataset_quality.warnings?.length > 0 && (
                <ul className="mt-2 text-[11px] text-amber-300/90 list-disc pl-4 space-y-0.5">
                  {p.dataset_quality.warnings.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              )}
            </>
          ) : <p className="hint">Not recorded for this version.</p>}
        </Card>
      </div>

      <Card title="Registered model versions" bodyClass="p-0">
        <table className="table">
          <thead><tr><th>Version</th><th>Algorithm</th><th className="text-right">Training rows</th><th>Proxy labels</th><th>Registered</th></tr></thead>
          <tbody>
            {(models.data?.models || []).map((m) => (
              <tr key={m.id}>
                <td className="mono">{m.version_tag}{m.is_active && <span className="badge-green ml-1.5">active</span>}</td>
                <td>{ALGO_LABEL[m.algorithm] || m.algorithm}</td>
                <td className="text-right mono">{m.training_rows}</td>
                <td>{m.is_proxy_label ? 'yes' : 'no'}</td>
                <td className="hint">{m.created_at ? new Date(m.created_at).toLocaleString() : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Disclaimer>{p.disclaimer}</Disclaimer>
    </div>
  )
}
