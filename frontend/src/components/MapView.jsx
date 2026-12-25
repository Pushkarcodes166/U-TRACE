import { useEffect, useMemo, useRef, useState } from 'react'
import { MapContainer, Polyline, Polygon, Popup, Rectangle, TileLayer, Tooltip, useMap, useMapEvents } from 'react-leaflet'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { CHANGE_STYLES, CLASS_COLORS, fmtArea, prettyType } from '../lib/format'

const MUMBAI = [19.045, 72.870]

/* Basemaps. All free / no API key: OSM raster, and CARTO dark tiles for the
   intelligence view. Sentinel-2 imagery is shown as our own derived layer
   (classification mask / change polygons) rather than a Google basemap. */
const BASEMAPS = {
  /* Tiles are served through our own API (/api/tiles/...) rather than straight from
     the provider. Two reasons, both real:
       1. A sandboxed preview iframe has no external network, so direct OSM/Esri tile
          requests fail and the map renders as a black rectangle while the overlays
          still draw — it looks like a broken map component when it is a blocked tile.
       2. One origin means no mixed-origin policy surprises, and the backend can cache
          tiles on disk.
     The dark look is the OSM raster inverted in CSS: CARTO's dark tiles return an
     "API KEY REQUIRED" watermark, so shipping them would ship a broken basemap. */
  dark: {
    url: '/api/tiles/osm/{z}/{x}/{y}.png',
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    label: 'Dark (OSM)',
    dark: true
  },
  osm: {
    url: '/api/tiles/osm/{z}/{x}/{y}.png',
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    label: 'OpenStreetMap'
  },
  hot: {
    url: '/api/tiles/osm_hot/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap contributors, Humanitarian style &copy; HOT',
    label: 'Humanitarian'
  },
  satellite: {
    url: '/api/tiles/esri_imagery/{z}/{x}/{y}.png',
    attribution: 'Imagery &copy; Esri, Maxar, Earthstar Geographics, the GIS User Community',
    label: 'Satellite imagery'
  }
}

/* Reports whether the basemap actually painted. A tile layer that fails silently is
   the worst failure mode for a GIS view: the overlays draw, so the page looks healthy
   while the user sees a black box and assumes the app is broken. */
function BasemapHealth({ onState }) {
  const map = useMap()
  useEffect(() => {
    let ok = 0
    let bad = 0
    const onLoad = () => { ok += 1; if (ok > 0) onState('ok') }
    const onError = () => {
      bad += 1
      if (ok === 0 && bad >= 3) onState('blocked')
    }
    map.eachLayer((l) => {
      if (l instanceof L.TileLayer) {
        l.on('tileload', onLoad)
        l.on('tileerror', onError)
      }
    })
    return () => {
      map.eachLayer((l) => {
        if (l instanceof L.TileLayer) {
          l.off('tileload', onLoad)
          l.off('tileerror', onError)
        }
      })
    }
  }, [map, onState])
  return null
}

function FitTo({ geometry, deps = [] }) {
  const map = useMap()
  useEffect(() => {
    if (!geometry) return
    try {
      const layer = L.geoJSON(geometry)
      const b = layer.getBounds()
      if (b.isValid()) map.fitBounds(b, { padding: [24, 24], maxZoom: 16 })
    } catch { /* ignore invalid geometry */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(deps), map])
  return null
}

function DrawHandler({ mode, onDraw, onVertices, finishSignal = 0 }) {
  const map = useMap()
  const [points, setPoints] = useState([])
  const drawing = useRef(null)

  /* Publish the in-progress ring so the parent can offer "Finish". Without this the
     polygon tool has no way to close: every click just adds another vertex. */
  useEffect(() => { if (onVertices) onVertices(points) }, [points, onVertices])

  useMapEvents({
    click(e) {
      if (mode === 'none') return
      if (mode === 'rectangle') {
        if (!drawing.current) {
          drawing.current = L.latLng(e.latlng.lat, e.latlng.lng)
        } else {
          const a = drawing.current
          onDraw({
            type: 'Polygon',
            coordinates: [[
              [a.lng, a.lat], [e.latlng.lng, a.lat],
              [e.latlng.lng, e.latlng.lat], [a.lng, e.latlng.lat], [a.lng, a.lat]
            ]]
          })
          drawing.current = null
        }
      } else if (mode === 'polygon') {
        const next = [...points, [e.latlng.lat, e.latlng.lng]]
        setPoints(next)
      }
    }
  })

  useEffect(() => {
    if (mode === 'none') { setPoints([]); drawing.current = null }
  }, [mode])

  /* Close the ring when the parent asks (the "Finish" button) or on double-click. */
  const finish = () => {
    if (points.length >= 3) {
      const ring = points.map(([lat, lng]) => [lng, lat])
      ring.push([ring[0][0], ring[0][1]])
      onDraw({ type: 'Polygon', coordinates: [ring] })
      setPoints([])
    }
  }

  const lastSignal = useRef(0)
  useEffect(() => {
    if (finishSignal && finishSignal !== lastSignal.current) {
      lastSignal.current = finishSignal
      finish()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finishSignal])

  if (mode === 'polygon' && points.length) {
    return (
      <>
        <Polyline positions={points} pathOptions={{ color: '#e05514', dashArray: '5 4', weight: 2 }} />
        {points.map((p, i) => (
          <Polyline key={i} positions={[p, p]} pathOptions={{ color: '#e05514' }} />
        ))}
        {points.length >= 3 && (
          <Polygon positions={points} pathOptions={{ color: '#e05514', fillOpacity: 0.08 }}>
            <Tooltip permanent direction="center">click again to add · use Finish in the panel</Tooltip>
          </Polygon>
        )}
      </>
    )
  }
  return null
}

export default function MapView({
  aoi = null,
  parcels = [],
  changes = [],
  builtup = [],
  buildings = [],
  selectedBuildingId = null,
  onSelectBuilding = null,
  selectedParcelId = null,
  onSelectParcel = null,
  onSelectChange = null,
  height = 520,
  fitTo = null,
  showBasemapSwitch = true,
  drawMode = 'none',
  onDraw = null,
  onVertices = null,
  finishSignal = 0,
  overlapGeo = null,
  selectedChangeId = null,
  showLegend = true,
  extraLayers = null
}) {
  const [basemap, setBasemap] = useState('dark')
  const [tileState, setTileState] = useState('loading')
  const [layers, setLayers] = useState({
    aoi: true, parcels: true, changes: true, builtup: false, buildings: true, overlap: true
  })

  const changeGroups = useMemo(() => {
    const g = {}
    changes.forEach((c) => { (g[c.change_type] ||= []).push(c) })
    return g
  }, [changes])

  const aoiGeo = aoi?.geometry || null

  return (
    <div className="relative rounded-lg overflow-hidden border border-white/10" style={{ height }}>
      <MapContainer center={MUMBAI} zoom={12} scrollWheelZoom preferCanvas
        style={{ height: '100%', width: '100%' }}>
        <TileLayer
          key={basemap}
          url={BASEMAPS[basemap].url}
          attribution={BASEMAPS[basemap].attribution}
          subdomains={BASEMAPS[basemap].subdomains || 'abc'}
          className={BASEMAPS[basemap].dark ? 'basemap-dark' : ''}
          maxZoom={19}
        />
        <BasemapHealth onState={setTileState} />
        <FitTo geometry={fitTo || aoiGeo} deps={[aoi?.id, fitTo ? 1 : 0]} />
        <DrawHandler mode={drawMode} onDraw={onDraw} onVertices={onVertices}
          finishSignal={finishSignal} />

        {aoiGeo && layers.aoi && (
          <Polygon
            positions={L.geoJSON(aoiGeo).getLayers().flatMap((l) =>
              l.getLatLngs ? [l.getLatLngs()[0]] : [])}
            pathOptions={{ color: '#38bdf8', weight: 2, fillOpacity: 0.03, dashArray: '6 5' }}
          >
            <Tooltip sticky>{aoi.name}</Tooltip>
          </Polygon>
        )}

        {layers.builtup && builtup.map((b, i) => (
          b.geometry ? (
            <Polygon key={`bu-${i}`}
              positions={L.geoJSON(b.geometry).getLayers()[0]?.getLatLngs?.()[0] || []}
              pathOptions={{ color: '#e05514', weight: 0.6, fillOpacity: 0.28, fillColor: '#e05514' }}>
              <Tooltip>Built-up region · {fmtArea(b.area_sqm)}</Tooltip>
            </Polygon>
          ) : null
        ))}

        {layers.changes && Object.entries(changeGroups).map(([type, feats]) => {
          const st = CHANGE_STYLES[type] || { color: '#888' }
          const isPersistent = type === 'persistent_builtup'
          return feats.map((c) => {
            const rings = (() => {
              try { return L.geoJSON(c.geometry).getLayers()[0]?.getLatLngs?.()[0] || [] }
              catch { return [] }
            })()
            if (!rings.length) return null
            const belowMmu = c.meets_minimum_mapping_unit === false
            return (
              <Polygon
                key={`ch-${c.id}`}
                positions={rings}
                eventHandlers={{ click: () => onSelectChange && onSelectChange(c) }}
                pathOptions={{
                  color: st.color,
                  weight: selectedChangeId === c.id ? 3 : (isPersistent ? 0.5 : (belowMmu ? 1.1 : 1.6)),
                  dashArray: belowMmu ? '3 3' : null,
                  fillColor: st.color,
                  fillOpacity: isPersistent ? 0.10 : (belowMmu ? 0.16 : (selectedChangeId === c.id ? 0.45 : 0.30))
                }}
              >
                <Tooltip sticky>
                  <div className="font-semibold">{prettyType(c.change_type)}</div>
                  <div>{fmtArea(c.area_sqm)}{c.confidence == null ? '' : ` · confidence ${Number(c.confidence).toFixed(2)}`}</div>
                  {c.earlier_date && <div className="opacity-70">{c.earlier_date} → {c.later_date}</div>}
                  {belowMmu && <div className="text-sky-300">Below minimum mapping unit — preliminary pixel patch</div>}
                  {c.is_screen_candidate && <div className="text-amber-300">Screening only — not a legal finding</div>}
                </Tooltip>
              </Polygon>
            )
          })
        })}

        {layers.parcels && parcels.map((p) => {
          const rings = (() => {
            try { return L.geoJSON(p.geometry).getLayers()[0]?.getLatLngs?.()[0] || [] }
            catch { return [] }
          })()
          if (!rings.length) return null
          const sel = selectedParcelId === p.id
          return (
            <Polygon
              key={`p-${p.id}`}
              positions={rings}
              eventHandlers={{ click: () => onSelectParcel && onSelectParcel(p) }}
              pathOptions={{
                color: sel ? '#facc15' : (p.is_demonstration ? '#a78bfa' : '#22d3ee'),
                weight: sel ? 3 : 1.3,
                dashArray: p.is_demonstration ? '3 3' : null,
                fillOpacity: sel ? 0.22 : 0.05,
                fillColor: sel ? '#facc15' : (p.is_demonstration ? '#a78bfa' : '#22d3ee')
              }}
            >
              <Tooltip sticky>
                <div className="font-semibold">{p.external_id}</div>
                <div>{fmtArea(p.area_sqm)}</div>
                {p.is_demonstration && <div className="text-amber-300">Demonstration geometry</div>}
                {p.verification_status && <div className="opacity-70">{p.verification_status.replace(/_/g, ' ')}</div>}
              </Tooltip>
            </Polygon>
          )
        })}

        {overlapGeo && layers.overlap && (() => {
          try {
            const rings = L.geoJSON(overlapGeo).getLayers()[0]?.getLatLngs?.()[0] || []
            return rings.length ? (
              <Polygon positions={rings}
                pathOptions={{ color: '#ff2d55', weight: 2.5, fillColor: '#ff2d55', fillOpacity: 0.45 }}>
                <Tooltip sticky>Parcel ∩ change region (overlap)</Tooltip>
              </Polygon>
            ) : null
          } catch { return null }
        })()}

        {/* Draw footprints last so change overlays and parcels cannot hide them. */}
        {layers.buildings && buildings.map((building) => {
          const positions = (() => {
            try { return L.geoJSON(building.geometry).getLayers()[0]?.getLatLngs?.() || [] }
            catch { return [] }
          })()
          if (!positions.length) return null
          const properties = building.properties || {}
          const hasSacId = Boolean(properties.SAC_NUMBER)
          const selected = String(selectedBuildingId) === String(building.id)
          const footprintColor = hasSacId ? '#84cc16' : '#f59e0b'
          const footprintEdge = hasSacId ? '#ecfccb' : '#fef3c7'
          return (
            <Polygon key={`building-${building.id}`} positions={positions}
              eventHandlers={{ click: () => onSelectBuilding && onSelectBuilding(building) }}
              pathOptions={{
                color: selected ? '#fff7ed' : footprintEdge,
                weight: selected ? 3.4 : 2.1,
                fillColor: selected ? '#f97316' : footprintColor,
                fillOpacity: selected ? 0.72 : 0.48,
                opacity: 1
              }}>
              <Tooltip sticky>
                <div className="font-semibold">{properties.SAC_NUMBER || `Source record #${building.id}`}</div>
                <div>{!hasSacId ? 'No SAC / BMC ID in source' : building.id_crosscheck_status === 'matched_geometry'
                  ? 'SAC + footprint match in second public layer · portal not checked'
                  : building.id_crosscheck_status === 'id_match_geometry_mismatch'
                    ? 'SAC present; second-layer footprint differs · portal not checked'
                    : building.id_crosscheck_status === 'not_found'
                      ? 'SAC not found in second public layer · portal not checked'
                      : 'SAC ID present in public layer · cross-check not checked or unavailable · portal not checked'}</div>
                {properties.NAME && <div>{properties.NAME}</div>}
                {properties.ADDRESS && <div>{properties.ADDRESS}</div>}
                {properties.WARD && <div className="opacity-70">Ward {properties.WARD}</div>}
              </Tooltip>
            </Polygon>
          )
        })}

        {extraLayers}
      </MapContainer>

      {/* A blocked basemap must say so. Without this the overlays still draw and the
          user sees a black box, which reads as "the map is broken". */}
      {tileState === 'blocked' && (
        <div className="absolute top-2.5 left-14 z-[500] max-w-[340px] rounded-md border border-amber-400/40 bg-ink-800/95 px-2.5 py-2">
          <div className="text-[11px] font-semibold text-amber-300">Basemap tiles unavailable</div>
          <div className="mt-0.5 text-[10.5px] leading-snug text-slate2-300">
            The tile service could not be reached from this browser, so the background
            is blank. Overlays (including BMC building footprints) are still live and
            interactive. In a sandboxed preview this is expected — open the app in a
            normal browser tab to see the basemap.
          </div>
        </div>
      )}

      {/* basemap switcher */}
      {showBasemapSwitch && (
        <div className="absolute top-2.5 right-2.5 z-[500] flex flex-col gap-1">
          <div className="bg-ink-800/95 border border-white/10 rounded-md p-1 flex flex-col gap-0.5">
            {Object.entries(BASEMAPS).map(([k, v]) => (
              <button key={k} onClick={() => setBasemap(k)}
                className={`text-[10.5px] px-2 py-1 rounded text-left ${basemap === k ? 'bg-accent text-white' : 'text-slate2-300 hover:bg-white/5'}`}>
                {v.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* layer + legend panel */}
      {showLegend && (
        <div className="absolute bottom-2.5 left-2.5 z-[500] bg-ink-800/95 border border-white/10 rounded-md px-2.5 py-2 text-[10.5px] space-y-1.5 max-w-[220px]">
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {[['aoi', 'AOI'], ['buildings', 'BMC buildings'], ['parcels', 'Parcels'], ['changes', 'Change'], ['builtup', 'Built-up'], ['overlap', 'Overlap']].map(([k, lbl]) => (
              <label key={k} className="flex items-center gap-1 cursor-pointer select-none text-slate2-300">
                <input type="checkbox" className="accent-accent h-3 w-3" checked={layers[k]}
                  onChange={(e) => setLayers((s) => ({ ...s, [k]: e.target.checked }))} />
                {lbl}
              </label>
            ))}
          </div>
          {layers.buildings && buildings.length > 0 && (
            <div className="border-t border-white/10 pt-1.5 space-y-0.5 text-[9.5px] text-slate2-300">
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-sm border border-lime-100" style={{ background: '#84cc16' }} />
                SAC value present in source · portal not checked
              </div>
              <div className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-sm border border-amber-100" style={{ background: '#f59e0b' }} />
                No SAC / BMC ID in source
              </div>
            </div>
          )}
          {layers.changes && (
            <div className="border-t border-white/10 pt-1.5 space-y-0.5">
              {Object.entries(CHANGE_STYLES)
                .filter(([t]) => changeGroups[t])
                .map(([t, s]) => (
                  <div key={t} className="flex items-center gap-1.5 text-slate2-300">
                    <span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />
                    {s.label} <span className="opacity-60">({changeGroups[t].length})</span>
                  </div>
                ))}
            </div>
          )}
          {layers.parcels && parcels.length > 0 && (
            <div className="border-t border-white/10 pt-1.5 flex items-center gap-1.5 text-slate2-300">
              <span className="h-2 w-3 border border-violet-400" style={{ borderStyle: 'dashed' }} />
              Demonstration parcel
            </div>
          )}
        </div>
      )}

      {drawMode !== 'none' && (
        <div className="absolute top-2.5 left-2.5 z-[500] bg-accent/95 text-white text-[11px] px-2.5 py-1.5 rounded">
          {drawMode === 'rectangle' ? 'Click two opposite corners to define the AOI' : 'Click to add polygon vertices'}
        </div>
      )}
    </div>
  )
}
