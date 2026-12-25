import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { endpoints } from '../lib/api'

const NAV = [
  { to: '/', label: 'Dashboard', end: true, icon: '▦' },
  { to: '/map', label: 'GIS Map', icon: '◈' },
  { to: '/aoi-analysis', label: 'AOI Intelligence', icon: '⌖' },
  { to: '/satellite', label: 'Satellite Monitoring', icon: '◎' },
  { to: '/landcover', label: 'Land Cover & Detection', icon: '▪' },
  { to: '/change', label: 'Change Detection', icon: '⇄' },
  { to: '/parcels', label: 'Land Parcel Intelligence', icon: '⬡' },
  { to: '/encroachment', label: 'Encroachment Analysis', icon: '⚑' },
  { to: '/review', label: 'Evidence & Verification', icon: '✓' },
  { to: '/reports', label: 'Reports', icon: '▤' },
  { to: '/model', label: 'Model Performance', icon: '◉' },
  { to: '/sources', label: 'Data Sources', icon: '⛁' },
  { to: '/settings', label: 'Settings', icon: '⚙' }
]

function HealthDot() {
  const [h, setH] = useState(null)
  useEffect(() => {
    let alive = true
    const tick = () => endpoints.health().then((d) => alive && setH(d)).catch(() => alive && setH({ status: 'offline' }))
    tick()
    const id = setInterval(tick, 30000)
    return () => { alive = false; clearInterval(id) }
  }, [])
  const ok = h?.status === 'ok'
  return (
    <div className="px-3 py-2.5 border-t border-white/5 text-[10.5px] space-y-1.5">
      <div className="flex items-center gap-1.5">
        <span className={`h-1.5 w-1.5 rounded-full ${ok ? 'bg-emerald-400' : h ? 'bg-red-400' : 'bg-slate2-400'}`} />
        <span className="text-slate2-300">
          {h ? (ok ? 'Backend online' : h.status === 'degraded' ? 'Backend degraded' : 'Backend unreachable') : 'Connecting…'}
        </span>
      </div>
      {h?.database && (
        <div className="text-slate2-400 leading-snug">
          PostGIS {h.database.connected ? h.database.postgis_version : 'offline'}
          {h.database.connected && ` · ${h.database.table_count} tables`}
        </div>
      )}
      {h?.model_artifacts !== undefined && (
        <div className="text-slate2-400">{h.model_artifacts} model artifact{h.model_artifacts === 1 ? '' : 's'}</div>
      )}
    </div>
  )
}

export default function Layout() {
  const [open, setOpen] = useState(false)
  const loc = useLocation()
  useEffect(() => { setOpen(false) }, [loc.pathname])

  return (
    <div className="flex h-full">
      {/* sidebar */}
      <aside className={`fixed lg:static z-[900] h-full w-60 shrink-0 bg-ink-800 border-r border-white/5 flex flex-col transition-transform ${open ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}`}>
        <div className="px-4 py-4 border-b border-white/5">
          <div className="flex items-center gap-2">
            <div className="h-8 w-8 rounded bg-accent flex items-center justify-center font-bold text-white text-[13px]">UT</div>
            <div>
              <div className="text-[13.5px] font-bold text-white tracking-tight leading-none">U-TRACE</div>
              <div className="text-[9.5px] text-slate2-400 mt-1 leading-tight">Urban Land Intelligence</div>
            </div>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto py-2">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}
              className={({ isActive }) =>
                `flex items-center gap-2.5 px-4 py-2 text-[12.5px] border-l-2 ${isActive
                  ? 'border-accent bg-white/5 text-white font-medium'
                  : 'border-transparent text-slate2-300 hover:text-white hover:bg-white/[0.03]'}`}>
              <span className="text-[13px] opacity-70 w-3.5 text-center">{n.icon}</span>
              <span className="truncate">{n.label}</span>
            </NavLink>
          ))}
        </nav>
        <HealthDot />
      </aside>

      {open && <div className="fixed inset-0 bg-black/60 z-[800] lg:hidden" onClick={() => setOpen(false)} />}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-12 shrink-0 border-b border-white/5 bg-ink-800/70 backdrop-blur flex items-center gap-3 px-4">
          <button className="lg:hidden btn btn-sm" onClick={() => setOpen(true)}>☰</button>
          <div className="text-[11.5px] text-slate2-400 truncate">
            Mumbai · Maharashtra · <span className="text-slate2-300">Pilot study area</span>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <span className="hidden sm:inline text-[10.5px] text-slate2-400">
              Satellite-derived candidates — verification required
            </span>
          </div>
        </header>
        <main className="flex-1 overflow-y-auto p-4 lg:p-6">
          <Outlet />
        </main>
        <footer className="shrink-0 border-t border-white/5 px-4 py-2 text-[10.5px] text-slate2-400 flex flex-wrap gap-x-4 gap-y-1">
          <span>U-TRACE v1.0.0</span>
          <span>AI-Powered Urban Land Monitoring and Spatial Encroachment Intelligence</span>
          <span className="ml-auto">Findings are machine candidates, not legal determinations.</span>
        </footer>
      </div>
    </div>
  )
}
