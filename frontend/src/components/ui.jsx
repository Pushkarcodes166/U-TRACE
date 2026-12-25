import { useCallback, useEffect, useRef, useState } from 'react'
import { statusMeta } from '../lib/format'

/* ------------------------------------------------------------------ layout -- */
export function PageHeader({ title, subtitle, children }) {
  return (
    <div className="flex items-start justify-between gap-4 mb-5 flex-wrap">
      <div>
        <h1 className="text-xl font-semibold text-white tracking-tight">{title}</h1>
        {subtitle && <p className="text-[12.5px] text-slate2-400 mt-1 max-w-3xl leading-relaxed">{subtitle}</p>}
      </div>
      <div className="flex items-center gap-2 flex-wrap">{children}</div>
    </div>
  )
}

export function Card({ title, right, children, className = '', bodyClass = 'p-4' }) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && (
        <header className="flex items-center justify-between gap-3 px-4 py-2.5 border-b border-white/5">
          <h2 className="text-[13px] font-semibold text-white">{title}</h2>
          {right}
        </header>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  )
}

export function Kpi({ label, value, sub, tone = 'default', onClick }) {
  const toneCls =
    tone === 'warn' ? 'text-amber-300'
      : tone === 'danger' ? 'text-red-300'
        : tone === 'good' ? 'text-emerald-300'
          : 'text-white'
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      className={`kpi text-left ${onClick ? 'hover:border-white/15 cursor-pointer' : 'cursor-default'}`}
    >
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value ${toneCls}`}>{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </button>
  )
}

/* ------------------------------------------------------------------- state -- */
export function Loading({ label = 'Loading…' }) {
  return (
    <div className="flex items-center gap-2.5 text-[12.5px] text-slate2-400 py-6">
      <span className="h-3.5 w-3.5 rounded-full border-2 border-accent/70 border-t-transparent animate-spin" />
      {label}
    </div>
  )
}

export function ErrorBox({ error, onRetry }) {
  if (!error) return null
  const msg = error.friendly || error.message || String(error)
  return (
    <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-[12.5px] text-red-200">
      <div className="font-semibold mb-1">Request failed</div>
      <div className="mono break-words whitespace-pre-wrap">{msg}</div>
      {onRetry && (
        <button className="btn btn-sm mt-2 border-red-400/40" onClick={onRetry}>Retry</button>
      )}
    </div>
  )
}

export function Empty({ title, hint, action }) {
  return (
    <div className="text-center py-10 px-4">
      <p className="text-[13px] text-slate2-300 font-medium">{title}</p>
      {hint && <p className="hint mt-1.5 max-w-md mx-auto">{hint}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

/* ------------------------------------------------------------------ status -- */
export function StatusBadge({ status }) {
  const m = statusMeta(status)
  return <span className={m.cls}>{m.label}</span>
}

export function Pill({ children, tone = 'grey' }) {
  return <span className={`badge-${tone}`}>{children}</span>
}

export function DemoTag({ show = true }) {
  if (!show) return null
  return <span className="badge-amber" title="Synthetic geometry — not a real municipal record">Demo data</span>
}

/* -------------------------------------------------------------------- jobs -- */
export function JobProgress({ job, label }) {
  if (!job) return null
  const pct = Math.max(0, Math.min(100, job.progress_pct ?? 0))
  const failed = job.status === 'failed'
  return (
    <div className={`rounded-md border px-3 py-2.5 ${failed ? 'border-red-500/40 bg-red-500/10' : 'border-white/10 bg-ink-700/60'}`}>
      <div className="flex items-center justify-between text-[11.5px] mb-1.5 gap-3">
        <span className="font-medium text-slate-200">
          {label || job.job_type}{job.stage ? ` · ${job.stage}` : ''}
        </span>
        <span className={`mono ${failed ? 'text-red-300' : 'text-slate2-300'}`}>
          {failed ? 'failed' : `${pct}%`}
        </span>
      </div>
      <div className="h-1.5 rounded bg-white/10 overflow-hidden">
        <div
          className={`h-full transition-all duration-500 ${failed ? 'bg-red-500' : 'bg-accent'}`}
          style={{ width: `${failed ? 100 : pct}%` }}
        />
      </div>
      {failed && job.error_detail && (
        <pre className="mono mt-2 text-[10.5px] text-red-200 whitespace-pre-wrap max-h-32 overflow-auto">
          {String(job.error_detail).slice(0, 1200)}
        </pre>
      )}
    </div>
  )
}

/* --------------------------------------------------------------- utilities -- */
export function Json({ data, max = 320 }) {
  return (
    <pre className="mono bg-ink-900/70 border border-white/5 rounded p-2 overflow-auto text-[10.5px] text-slate2-300"
      style={{ maxHeight: max }}>
      {JSON.stringify(data, null, 2)}
    </pre>
  )
}

export function Field({ label, value, mono = false }) {
  return (
    <div className="flex flex-col gap-0.5 py-1">
      <span className="text-[10.5px] uppercase tracking-wider text-slate2-400 font-medium">{label}</span>
      <span className={`text-[12.5px] text-slate-100 ${mono ? 'mono' : ''} break-words`}>
        {value === null || value === undefined || value === '' ? '—' : value}
      </span>
    </div>
  )
}

export function useAsync(fn, deps = [], { immediate = true } = {}) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(immediate)
  const alive = useRef(true)

  // StrictMode mounts, unmounts and remounts in development. The ref must be
  // re-armed on mount, otherwise the remounted component can never accept data
  // and the view hangs on its loading state forever.
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const run = useCallback(async () => {
    setLoading(true); setError(null)
    try {
      const d = await fn()
      if (alive.current) setData(d)
      return d
    } catch (e) {
      if (alive.current) setError(e)
      return null
    } finally {
      if (alive.current) setLoading(false)
    }
  }, deps) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (immediate) run() }, [run]) // eslint-disable-line react-hooks/exhaustive-deps

  return { data, error, loading, reload: run, setData }
}

export function Spinner({ size = 14 }) {
  return <span className="inline-block rounded-full border-2 border-accent/70 border-t-transparent animate-spin"
    style={{ width: size, height: size }} />
}

export function Disclaimer({ children }) {
  return (
    <p className="text-[11px] text-slate2-400 leading-relaxed border-l-2 border-accent/50 pl-2.5">
      {children}
    </p>
  )
}
