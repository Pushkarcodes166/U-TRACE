import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import MapView from '../components/MapView'
import { endpoints, pollJob } from '../lib/api'
import { fmtArea, fmtDate, fmtNum, prettyType } from '../lib/format'
import { Card, ErrorBox, Field, JobProgress, Loading, PageHeader, useAsync } from '../components/ui'

const BUILDINGS_PAGE_SIZE = 25
const BUILDINGS_BATCH_SIZE = 1000

function buildingCrosscheckLabel(status) {
  if (status === 'matched_geometry') return 'SAC + footprint matched in second public GIS layer'
  if (status === 'id_match_geometry_mismatch') return 'SAC found; second-layer footprint differs'
  if (status === 'not_found') return 'SAC not found in second public GIS layer'
  if (status === 'not_checked_format') return 'Not checked — source ID format unsupported'
  if (status === 'no_source_id') return 'Not applicable — no source SAC value'
  if (status === 'unavailable') return 'Not checked — second layer unavailable'
  return 'Not checked — no cross-layer result'
}

export default function MapPage() {
  const navigate = useNavigate()
  const aois = useAsync(() => endpoints.aois(), [])
  const [aoiId, setAoiId] = useState(null)
  const [parcels, setParcels] = useState([])
  const [changes, setChanges] = useState([])
  const [builtup, setBuiltup] = useState([])
  const [buildingPage, setBuildingPage] = useState(0)
  const [buildingIdFilter, setBuildingIdFilter] = useState('all')
  const [buildingResults, setBuildingResults] = useState(null)
  const [buildingLoading, setBuildingLoading] = useState(false)
  const [buildingBatchLoading, setBuildingBatchLoading] = useState(false)
  const [buildingError, setBuildingError] = useState(null)
  const [buildingBatchError, setBuildingBatchError] = useState(null)
  const [buildingRetry, setBuildingRetry] = useState(0)
  const buildingAoiRef = useRef(null)
  const [selectedBuilding, setSelectedBuilding] = useState(null)
  const [aoiAnalysis, setAoiAnalysis] = useState(null)
  const [aoiAnalysisJob, setAoiAnalysisJob] = useState(null)
  const [screenError, setScreenError] = useState(null)
  const [selParcel, setSelParcel] = useState(null)
  const [selChange, setSelChange] = useState(null)
  const [changeDetail, setChangeDetail] = useState(null)
  const [drawMode, setDrawMode] = useState('none')
  const [vertices, setVertices] = useState([])
  const [finishSignal, setFinishSignal] = useState(0)
  const [pendingGeom, setPendingGeom] = useState(null)
  const [aoiName, setAoiName] = useState('')
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState(null)

  useEffect(() => {
    let active = true
    if (!aoiId) {
      setParcels([])
      setChanges([])
      setBuiltup([])
      setAoiAnalysis(null)
      setAoiAnalysisJob(null)
      setScreenError(null)
      setSelParcel(null)
      setSelChange(null)
      setChangeDetail(null)
      return () => { active = false }
    }

    setAoiAnalysis(null)
    setAoiAnalysisJob(null)
    setScreenError(null)
    endpoints.parcels({ page_size: 500 })
      .then((d) => { if (active) setParcels(d.parcels || []) })
      .catch(() => { if (active) setParcels([]) })
    endpoints.changeResults({ aoi_id: aoiId, min_confidence: 0.3 })
      .then((d) => { if (active) setChanges(d.features || []) })
      .catch(() => { if (active) setChanges([]) })
    endpoints.landcoverResults({ aoi_id: aoiId }).then(async (d) => {
      if (!active) return
      setBuiltup([])
      if (d.results?.length) {
        try {
          const det = await endpoints.observation(d.results[0].observation_id)
          if (active) setBuiltup((det.predictions?.[0]?.builtup_regions) || [])
        } catch { if (active) setBuiltup([]) }
      }
    }).catch(() => { if (active) setBuiltup([]) })

    const acceptAnalysis = (latest) => {
      if (!active || !latest) return
      setAoiAnalysisJob(latest)
      if (latest.status !== 'completed') return
      if (Number(latest.result?.aoi?.id) !== Number(aoiId)) {
        setScreenError({ friendly: `Latest analysis does not belong to selected AOI ${aoiId}; mismatched results were not displayed.` })
        return
      }
      setAoiAnalysis(latest.result)
    }
    const loadLatestScreen = async () => {
      try {
        const response = await endpoints.latestAoiAnalysis(aoiId)
        if (!active) return
        const latest = response?.analysis
        if (!latest) return
        acceptAnalysis(latest)
        if (latest.status === 'running') {
          const final = await pollJob(latest.id, {
            onUpdate: (value) => { if (active) setAoiAnalysisJob(value) }
          })
          acceptAnalysis(final)
        }
      } catch (error) {
        if (active) setScreenError(error)
      }
    }
    loadLatestScreen()

    return () => { active = false }
  }, [aoiId])

  useEffect(() => {
    if (!aoiId) {
      buildingAoiRef.current = null
      setBuildingPage(0)
      setBuildingIdFilter('all')
      setBuildingResults(null)
      setBuildingError(null)
      setBuildingBatchError(null)
      setBuildingLoading(false)
      setBuildingBatchLoading(false)
      setSelectedBuilding(null)
      return undefined
    }
    buildingAoiRef.current = aoiId
    let active = true
    setBuildingLoading(true)
    setBuildingBatchLoading(false)
    setBuildingError(null)
    setBuildingBatchError(null)
    setBuildingResults(null)
    setSelectedBuilding(null)
    endpoints.aoiBuildings(aoiId, {
      offset: 0,
      limit: BUILDINGS_BATCH_SIZE
    })
      .then((result) => {
        if (!active) return
        if (Number(result?.aoi_id) !== Number(aoiId)) {
          throw { friendly: `Building results do not belong to selected AOI ${aoiId}; mismatched records were not displayed.` }
        }
        setBuildingResults(result)
      })
      .catch((error) => { if (active) setBuildingError(error) })
      .finally(() => { if (active) setBuildingLoading(false) })
    return () => { active = false }
  }, [aoiId, buildingRetry])

  const aoi = aois.data?.aois?.find((a) => a.id === aoiId) || null
  const screen = aoiAnalysis?.encroachment_screen || null
  const screenArea = screen?.candidate_pixel_area_sqm ?? screen?.area_sqm
  const legacyScreen = Boolean(
    screen && !Object.prototype.hasOwnProperty.call(screen, 'candidate_pixel_area_sqm')
  )
  const legacyZeroUnverifiable = Boolean(
    legacyScreen && screen.area_sqm != null && Number(screen.area_sqm) === 0 &&
    Number(screen.candidate_region_count) === 0
  )
  const mappedArea = screen?.mapped_area_sqm ?? screen?.area_sqm
  const mappedRegionCount = screen?.mapped_region_count ?? screen?.candidate_region_count
  const belowMmuRegionCount = screen?.below_minimum_mapping_unit_region_count ?? 0
  const candidateFeatures = (screen?.candidate_features || []).map((feature) => ({
    ...feature,
    id: `screen-${aoiId}-${feature.id}`,
    change_type: 'potential_encroachment',
    status: 'screening_only',
    is_screen_candidate: true,
    earlier_date: aoiAnalysis?.temporal_comparison?.earlier_date,
    later_date: aoiAnalysis?.temporal_comparison?.latest_date
  }))
  const mapChanges = [...changes, ...candidateFeatures]
  const noCandidatePatches = Boolean(
    screen && !legacyScreen && screen.status !== 'not_assessable' && screenArea != null &&
    Number(screenArea) === 0 && screen.candidate_region_count !== null &&
    screen.candidate_region_count !== undefined && Number(screen.candidate_region_count) === 0
  )
  const screenNotAssessable = Boolean(
    screen && (screen.status === 'not_assessable' || legacyScreen || screenArea == null)
  )
  const loadedBuildings = buildingResults?.buildings || []
  const sacIdCounts = new Map()
  for (const building of loadedBuildings) {
    const sacId = building.properties?.SAC_NUMBER
    if (sacId) sacIdCounts.set(sacId, (sacIdCounts.get(sacId) || 0) + 1)
  }
  const loadedRecordsWithSacId = [...sacIdCounts.values()].reduce((sum, count) => sum + count, 0)
  const crosscheckDefinitiveStatuses = new Set(['matched_geometry', 'id_match_geometry_mismatch', 'not_found'])
  const idBearingBuildings = loadedBuildings.filter((building) => Boolean(building.properties?.SAC_NUMBER))
  const crosscheckCheckedBuildings = idBearingBuildings.filter((building) => crosscheckDefinitiveStatuses.has(building.id_crosscheck_status))
  const crosscheckMatchedBuildings = loadedBuildings.filter((building) => building.id_crosscheck_status === 'matched_geometry')
  const crosscheckMatchedIds = new Set(crosscheckMatchedBuildings.map((building) => building.properties?.SAC_NUMBER).filter(Boolean))
  const crosscheckMismatchCount = loadedBuildings.filter((building) => building.id_crosscheck_status === 'id_match_geometry_mismatch').length
  const crosscheckNotFoundCount = loadedBuildings.filter((building) => building.id_crosscheck_status === 'not_found').length
  const crosscheckUnavailableCount = idBearingBuildings.length - crosscheckCheckedBuildings.length
  const loadedCrosscheckState = idBearingBuildings.length === 0 ? 'not_needed'
    : crosscheckUnavailableCount === 0 ? 'complete'
      : crosscheckCheckedBuildings.length > 0 ? 'partial' : 'unavailable'
  const filteredBuildings = loadedBuildings.filter((building) => {
    const hasSacId = Boolean(building.properties?.SAC_NUMBER)
    return buildingIdFilter === 'all' ||
      (buildingIdFilter === 'with_id' && hasSacId) ||
      (buildingIdFilter === 'missing_id' && !hasSacId)
  })
  const buildingPageCount = Math.ceil(filteredBuildings.length / BUILDINGS_PAGE_SIZE)
  const pageStart = filteredBuildings.length ? buildingPage * BUILDINGS_PAGE_SIZE + 1 : 0
  const pageEnd = Math.min((buildingPage + 1) * BUILDINGS_PAGE_SIZE, filteredBuildings.length)
  const visibleBuildings = filteredBuildings.slice(
    buildingPage * BUILDINGS_PAGE_SIZE,
    (buildingPage + 1) * BUILDINGS_PAGE_SIZE
  )

  const selectAoi = (value) => {
    const id = Number(value) || null
    buildingAoiRef.current = id
    setAoiId(id)
    setBuildingPage(0)
    setBuildingIdFilter('all')
    setBuildingResults(null)
    setBuildingError(null)
    setBuildingBatchError(null)
    setBuildingBatchLoading(false)
    setSelectedBuilding(null)
    setChanges([])
    setBuiltup([])
    setAoiAnalysis(null)
    setAoiAnalysisJob(null)
    setScreenError(null)
    setSelParcel(null)
    setSelChange(null)
    setChangeDetail(null)
  }

  const selectChange = async (c) => {
    setSelChange(c); setChangeDetail(null)
    if (c.is_screen_candidate) return
    try { setChangeDetail(await endpoints.changeDetail(c.id)) } catch { /* keep summary */ }
  }

  const loadNextBuildingBatch = async () => {
    const targetAoiId = aoiId
    const current = buildingResults
    if (!targetAoiId || !current?.has_more || buildingBatchLoading) return false
    const offset = current.buildings?.length || 0
    setBuildingBatchLoading(true)
    setBuildingBatchError(null)
    try {
      const next = await endpoints.aoiBuildings(targetAoiId, {
        offset,
        limit: BUILDINGS_BATCH_SIZE
      })
      if (buildingAoiRef.current !== targetAoiId) return false
      if (Number(next?.aoi_id) !== Number(targetAoiId)) {
        throw { friendly: `Building results do not belong to selected AOI ${targetAoiId}; mismatched records were not displayed.` }
      }
      setBuildingResults((previous) => {
        if (Number(previous?.aoi_id) !== Number(targetAoiId)) return previous
        const previousBuildings = previous.buildings || []
        const seen = new Set(previousBuildings.map((feature) => String(feature.id)))
        const appended = (next.buildings || []).filter((feature) => !seen.has(String(feature.id)))
        return {
          ...previous,
          ...next,
          offset: 0,
          returned: previousBuildings.length + appended.length,
          buildings: [...previousBuildings, ...appended]
        }
      })
      return true
    } catch (error) {
      if (buildingAoiRef.current === targetAoiId) setBuildingBatchError(error)
      return false
    } finally {
      if (buildingAoiRef.current === targetAoiId) setBuildingBatchLoading(false)
    }
  }

  const saveAoi = async () => {
    if (!pendingGeom) return
    setSaving(true); setMsg(null)
    try {
      const created = await endpoints.createAoi({
        name: aoiName || `AOI ${new Date().toLocaleString()}`,
        description: 'AOI drawn in the U-TRACE map interface',
        aoi_type: 'user_polygon',
        boundary_kind: 'user_drawn',
        geometry: pendingGeom,
        properties: { source_key: 'sentinel2_l2a', purpose: 'user-selected analysis window' }
      })
      setMsg({ ok: true, text: `AOI created (#${created.id}, ${fmtArea(created.area_sqm)}).` })
      setPendingGeom(null); setDrawMode('none'); setAoiName('')
      await aois.reload()
      selectAoi(String(created.id))
    } catch (e) {
      setMsg({ ok: false, text: e.friendly || e.message })
    } finally { setSaving(false) }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title="Interactive GIS Map"
        subtitle="Choose or draw an AOI to load its spatial context; none is preselected. Legend, layer controls and basemap switching are on the map itself."
      >
        <select className="input !w-auto" value={aoiId || ''} disabled={aois.loading}
          onChange={(e) => selectAoi(e.target.value)} aria-label="Select AOI">
          <option value="">Select an AOI…</option>
          {(aois.data?.aois || []).map((a) => (
            <option key={a.id} value={a.id}>{a.name} · {a.area_ha} ha</option>
          ))}
        </select>
        <button className="btn-primary" disabled={!aoi} onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>
          ✦ Analyse selected AOI
        </button>
        <button className={`btn ${drawMode === 'rectangle' ? 'bg-accent' : ''}`}
          onClick={() => { setDrawMode(drawMode === 'rectangle' ? 'none' : 'rectangle'); setVertices([]) }}>
          ▭ Draw AOI
        </button>
        <button className={`btn ${drawMode === 'polygon' ? 'bg-accent' : ''}`}
          onClick={() => { setDrawMode(drawMode === 'polygon' ? 'none' : 'polygon'); setVertices([]) }}>
          ⬠ Polygon
        </button>
        {drawMode === 'polygon' && (
          <span className="flex items-center gap-1.5">
            <span className="text-[11.5px] text-slate2-400">
              {vertices.length ? `${vertices.length} point${vertices.length === 1 ? '' : 's'}` : 'click to place points'}
            </span>
            <button className="btn-primary" disabled={vertices.length < 3}
              onClick={() => setFinishSignal((n) => n + 1)}>✓ Finish</button>
            <button className="btn" onClick={() => { setDrawMode('none'); setVertices([]) }}>Cancel</button>
          </span>
        )}
      </PageHeader>

      {aois.error && <ErrorBox error={aois.error} onRetry={aois.reload} />}
      {aois.loading && <Loading label="Loading AOIs…" />}

      {drawMode === 'rectangle' && (
        <Card title="Drawing a rectangle AOI">
          <p className="text-[12px] text-slate2-300">
            Click once for the first corner, then click again for the opposite corner.
            The AOI is created from the coverage of those two clicks and is measured in
            the metric CRS, not degrees.
          </p>
        </Card>
      )}

      {pendingGeom && (
        <Card title="New AOI from drawing">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex-1 min-w-[240px]">
              <label className="label">AOI name</label>
              <input className="input" value={aoiName} onChange={(e) => setAoiName(e.target.value)}
                placeholder="e.g. Wadala industrial block" />
            </div>
            <button className="btn-primary" disabled={saving} onClick={saveAoi}>{saving ? 'Saving…' : 'Save AOI'}</button>
            <button className="btn" onClick={() => { setPendingGeom(null); setDrawMode('none') }}>Discard</button>
          </div>
          {msg && <p className={`mt-2 text-[12px] ${msg.ok ? 'text-emerald-300' : 'text-red-300'}`}>{msg.text}</p>}
        </Card>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-4 gap-4">
        <div className="xl:col-span-3">
          <MapView
            aoi={aoi}
            parcels={parcels}
            changes={mapChanges}
            builtup={builtup}
            buildings={loadedBuildings}
            selectedBuildingId={selectedBuilding?.id}
            onSelectBuilding={setSelectedBuilding}
            selectedParcelId={selParcel?.id}
            selectedChangeId={selChange?.id}
            onSelectParcel={setSelParcel}
            onSelectChange={selectChange}
            drawMode={drawMode}
            onVertices={setVertices}
            finishSignal={finishSignal}
            onDraw={(g) => { setPendingGeom(g); setDrawMode('none'); setVertices([]) }}
            height={620}
          />
        </div>

        <div className="space-y-4">
          <Card title="Selected AOI">
            {aoi ? (
              <div className="space-y-1">
                <Field label="Name" value={aoi.name} />
                <Field label="Type" value={`${aoi.aoi_type} · ${aoi.boundary_kind}`} />
                <Field label="Area" value={fmtArea((aoi.area_sqm) || aoi.area_ha * 10000)} />
                <Field label="Observations" value={aoi.observation_count} />
                <Field label="Change regions" value={aoi.change_region_count} />
                {aoi.boundary_kind === 'provisional' && (
                  <p className="text-[10.5px] text-amber-300/90 mt-2 leading-relaxed">
                    Provisional study boundary from a public open-data source. Not a legal municipal boundary.
                  </p>
                )}
              </div>
            ) : <p className="hint">No AOI selected.</p>}
          </Card>

          <Card title="BMC buildings · SAC / MyBMC IDs"
            right={<a href="https://mybmcid.mcgm.gov.in/portal/apps/MyBMCID_BMCcitizen/"
              target="_blank" rel="noreferrer" className="text-[10.5px] text-sky-300 underline">Open portal ↗</a>}>
            {!aoi ? (
              <p className="hint">Select an AOI to query its building footprints and available SAC / MyBMC ID values.</p>
            ) : buildingLoading ? (
              <Loading label={`Loading building records for ${aoi.name}…`} />
            ) : buildingError ? (
              <>
                <ErrorBox error={buildingError} onRetry={() => setBuildingRetry((value) => value + 1)} />
                <p className="hint mt-2">The building source is separate from the AOI screen; no building details are being substituted.</p>
              </>
            ) : buildingResults ? (
              <div className="space-y-2">
                <div role="status" className="rounded-md border border-cyan-400/25 bg-cyan-500/10 px-2.5 py-2 text-[11.5px] text-cyan-100">
                  {buildingResults.total_records === 0
                    ? 'No SAC Buildings layer records intersect this AOI. This does not prove that no buildings exist.'
                    : `${Number(buildingResults.total_records).toLocaleString()} source building footprints intersect ${aoi.name}.`}
                </div>
                <div role="status" className="rounded-md border border-amber-400/25 bg-amber-500/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-amber-100">
                  BMC describes MyBMC ID as SAC-based. These source values are cross-checked against a separate public BUID/IPVS GIS layer where available; that confirms cross-layer consistency only. The citizen portal lookup was not performed, and the layers may share upstream data.
                  {' '}<a href="https://portal.mcgm.gov.in/irj/portal/anonymous/MyBMC-Building-ID?guest_user=english"
                    target="_blank" rel="noreferrer" className="underline">BMC ID explanation ↗</a>
                </div>
                {loadedCrosscheckState === 'complete' ? (
                  <div role="status" className="rounded-md border border-lime-400/25 bg-lime-500/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-lime-100">
                    Exact SAC + footprint match in BUID/IPVS: {crosscheckMatchedBuildings.length.toLocaleString()} / {loadedRecordsWithSacId.toLocaleString()} loaded ID-bearing records across {crosscheckMatchedIds.size.toLocaleString()} distinct IDs.
                    {crosscheckMismatchCount > 0 && ` ${crosscheckMismatchCount} record${crosscheckMismatchCount === 1 ? '' : 's'} had an ID match but different geometry.`}
                    {crosscheckNotFoundCount > 0 && ` ${crosscheckNotFoundCount} record${crosscheckNotFoundCount === 1 ? '' : 's'} had no exact ID match.`}
                    {' '}Not a citizen-portal verification.
                  </div>
                ) : loadedCrosscheckState === 'unavailable' || loadedCrosscheckState === 'partial' ? (
                  <div role="status" className="rounded-md border border-amber-400/25 bg-amber-500/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-amber-100">
                    BUID/IPVS cross-check {loadedCrosscheckState === 'partial' ? 'was partial' : 'is unavailable'} for {crosscheckUnavailableCount.toLocaleString()} loaded ID-bearing records. Per-record statuses appear where available; unchecked records remain unresolved.
                  </div>
                ) : null}
                {buildingResults.total_records > 0 && (
                  <div className="grid grid-cols-2 gap-x-2 rounded-md border border-white/10 bg-white/[0.025] px-2.5 py-1.5">
                    <Field label="Records with SAC / BMC ID" value={`${Number(buildingResults.records_with_sac_id || 0).toLocaleString()} / ${Number(buildingResults.total_records).toLocaleString()}`} />
                    <Field label="Distinct IDs in loaded map" value={sacIdCounts.size.toLocaleString()} />
                  </div>
                )}
                {loadedBuildings.length > 0 && (
                  <p className="text-[10.5px] text-slate2-400">
                    {loadedRecordsWithSacId.toLocaleString()} loaded footprints carry an ID across {sacIdCounts.size.toLocaleString()} distinct SAC values. Some IDs are shared across footprint records.
                  </p>
                )}
                {buildingResults.aoi_geometry_repaired && (
                  <div role="status" className="rounded-md border border-amber-400/30 bg-amber-500/10 px-2.5 py-2 text-[10.5px] text-amber-100">
                    The saved AOI geometry was invalid and was repaired only for this building query. The stored boundary was not changed; review it before relying on these matches.
                  </div>
                )}
                <p className="text-[10.5px] text-slate2-400 leading-relaxed">
                  Green means SAC_NUMBER is populated in the GIS record; a BUID/IPVS match means the same SAC and footprint appear in a second public layer, not that the citizen portal confirmed it. Values may repeat across source features. Taxpayer, account-holder, permit and legal-ownership details are not returned.
                </p>
                {buildingResults.source?.service_url && (
                  <a href={buildingResults.source.service_url} target="_blank" rel="noreferrer"
                    className="text-[10.5px] text-sky-300 underline break-all">SAC Buildings data layer ↗</a>
                )}
                {buildingResults.id_crosscheck?.service_url && (
                  <a href={buildingResults.id_crosscheck.service_url} target="_blank" rel="noreferrer"
                    className="block text-[10.5px] text-sky-300 underline break-all">BUID/IPVS consistency layer ↗</a>
                )}
                <div className="space-y-1.5">
                  <div className="grid grid-cols-3 gap-1 rounded-md bg-slate2-950/40 p-1">
                    {[
                      ['all', `All ${Number(buildingResults.total_records).toLocaleString()}`],
                      ['with_id', `Has ID ${Number(buildingResults.records_with_sac_id || 0).toLocaleString()}`],
                      ['missing_id', `No ID ${Number(buildingResults.records_without_sac_id ?? Math.max(0, Number(buildingResults.total_records) - Number(buildingResults.records_with_sac_id || 0))).toLocaleString()}`]
                    ].map(([value, label]) => (
                      <button key={value} type="button" aria-pressed={buildingIdFilter === value}
                        onClick={() => { setBuildingIdFilter(value); setBuildingPage(0); setSelectedBuilding(null) }}
                        className={`rounded px-1 py-1 text-[10px] ${buildingIdFilter === value
                          ? 'bg-cyan-500/20 text-cyan-100'
                          : 'text-slate2-400 hover:bg-white/5'}`}>
                        {label}
                      </button>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-slate2-400">
                    <span>Map draws all loaded matches; table is ID-filterable.</span>
                    <button type="button" className="text-sky-300 underline"
                      disabled={!buildingResults.has_more || buildingBatchLoading}
                      onClick={loadNextBuildingBatch}>
                      {buildingBatchLoading ? 'Loading more…' : buildingResults.has_more ? 'Load remaining AOI records' : 'All AOI records loaded'}
                    </button>
                  </div>
                  {buildingBatchError && (
                    <div role="alert" className="rounded-md border border-red-400/25 bg-red-500/5 px-2 py-1.5 text-[10.5px] text-red-200">
                      {buildingBatchError.friendly || buildingBatchError.message || 'Could not load remaining building records.'}
                    </div>
                  )}
                </div>
                {filteredBuildings.length > 0 ? (
                  <div className="max-h-64 overflow-auto space-y-1.5 pr-1" aria-label="Building records in selected AOI">
                    {visibleBuildings.map((building) => {
                      const p = building.properties || {}
                      const hasSacId = Boolean(p.SAC_NUMBER)
                      const selected = String(selectedBuilding?.id) === String(building.id)
                      return (
                        <button key={building.id} type="button" aria-pressed={selected}
                          onClick={() => setSelectedBuilding(building)}
                          className={`w-full rounded border px-2.5 py-2 text-left transition ${selected
                            ? 'border-amber-300/60 bg-amber-400/10'
                            : 'border-white/10 bg-white/[0.02] hover:bg-white/[0.05]'}`}>
                          <div className="flex items-center justify-between gap-2">
                            <span className={`mono text-[11px] ${hasSacId ? 'text-emerald-300' : 'text-amber-200'}`}>
                              {p.SAC_NUMBER || `No BMC ID · source #${building.id}`}
                            </span>
                            <span className={`shrink-0 rounded px-1 py-0.5 text-[9px] ${hasSacId
                              ? building.id_crosscheck_status === 'matched_geometry'
                                ? 'bg-lime-500/10 text-lime-300'
                                : building.id_crosscheck_status === 'id_match_geometry_mismatch' || building.id_crosscheck_status === 'not_found'
                                  ? 'bg-rose-500/10 text-rose-300'
                                  : 'bg-emerald-500/10 text-emerald-300'
                              : 'bg-amber-500/10 text-amber-200'}`}>
                              {!hasSacId ? 'ID missing' : building.id_crosscheck_status === 'matched_geometry'
                                ? 'BUID/IPVS match · portal not checked'
                                : building.id_crosscheck_status === 'id_match_geometry_mismatch'
                                  ? 'IPVS ID match · footprint differs'
                                  : building.id_crosscheck_status === 'not_found'
                                    ? 'Not found in IPVS · portal not checked'
                                    : 'ID present · IPVS unchecked'}
                            </span>
                          </div>
                          <div className="text-[11.5px] text-slate-100 mt-0.5">
                            {p.NAME || 'Name not recorded'}{p.USAGE ? ` · ${p.USAGE}` : ''}
                          </div>
                          <div className="text-[10.5px] text-slate2-400 mt-0.5 break-words">
                            {p.ADDRESS || 'Address not recorded'}{p.WARD ? ` · Ward ${p.WARD}` : ''}
                          </div>
                        </button>
                      )
                    })}
                  </div>
                ) : (
                  <p className="text-[10.5px] text-slate2-400 py-2">
                    {loadedBuildings.length === 0
                      ? 'No building footprints have loaded yet.'
                      : buildingIdFilter === 'with_id'
                        ? 'No loaded footprints have a SAC / BMC ID value.'
                        : 'Every loaded footprint has a SAC / BMC ID value.'}
                  </p>
                )}
                <div className="flex items-center justify-between gap-2 border-t border-white/5 pt-2">
                  <span className="text-[10.5px] text-slate2-400">
                    {filteredBuildings.length
                      ? `Showing ${pageStart}–${pageEnd} of ${filteredBuildings.length} loaded${buildingResults.has_more ? ' (more available)' : ''}`
                      : 'No records match this ID filter'}
                  </span>
                  <div className="flex gap-1.5">
                    <button className="btn btn-sm" disabled={buildingPage <= 0}
                      onClick={() => setBuildingPage((page) => Math.max(0, page - 1))}>Previous</button>
                    <button className="btn btn-sm" disabled={buildingPage >= buildingPageCount - 1}
                      onClick={() => setBuildingPage((page) => Math.min(buildingPageCount - 1, page + 1))}>Next</button>
                  </div>
                </div>
                {selectedBuilding && (
                  <div className="border-t border-white/10 pt-2">
                    <div className="text-[11.5px] font-semibold text-white mb-1">Selected building record</div>
                    <div className="grid grid-cols-2 gap-x-2">
                      <Field label="SAC / MyBMC ID" value={selectedBuilding.properties?.SAC_NUMBER || 'Blank in source record'} mono />
                      <Field label="Citizen portal lookup" value="Not checked — source value only" />
                      <Field label="BUID / IPVS cross-check" value={buildingCrosscheckLabel(selectedBuilding.id_crosscheck_status)} />
                      <Field label="Source record" value={selectedBuilding.id} mono />
                      <Field label="Building name" value={selectedBuilding.properties?.NAME} />
                      <Field label="Address" value={selectedBuilding.properties?.ADDRESS} />
                      <Field label="Ward" value={selectedBuilding.properties?.WARD} />
                      <Field label="Use (source)" value={selectedBuilding.properties?.USAGE} />
                      <Field label="Type (source)" value={selectedBuilding.properties?.TYPE} />
                      <Field label="Floors (source)" value={selectedBuilding.properties?.NO_OF_FLOO} />
                      <Field label="Units recorded" value={selectedBuilding.properties?.UNIT_CNT} />
                      <Field label="Construction" value={selectedBuilding.properties?.CONSTRUCTI} />
                      <Field label="Age field" value={selectedBuilding.properties?.AGE_BUILD} />
                      <Field label="Property class (source)" value={selectedBuilding.properties?.PROPERTY_T} />
                    </div>
                  </div>
                )}
              </div>
            ) : null}
          </Card>

          <Card title="Possible encroachment screen">
            {!aoi ? (
              <p className="hint">Select an AOI to see its own latest screening result.</p>
            ) : screen ? (
              <div className="space-y-2">
                <div className="text-[12px] font-semibold text-amber-200">{screen.label || 'Possible built-up conversion screen'}</div>
                {noCandidatePatches && (
                  <div role="status" className="rounded-md border border-emerald-400/25 bg-emerald-500/10 px-2.5 py-2 text-[11.5px] text-emerald-100">
                    No candidate pixels detected for {aoi.name}: {fmtArea(screenArea)}, 0 patches. This is not proof of no encroachment.
                  </div>
                )}
                {legacyScreen && (
                  <div role="status" className="rounded-md border border-amber-400/25 bg-amber-500/10 px-2.5 py-2 text-[11.5px] text-amber-100">
                    {legacyZeroUnverifiable
                      ? 'This saved screen predates pixel-level totals. Its reported zero cannot confirm an empty candidate mask because sub-MMU patches may have been filtered. Re-run this AOI to verify it.'
                      : 'This saved screen predates pixel-level totals, so its area may omit patches below the mapping unit. Re-run this AOI to refresh the raw screen total.'}
                  </div>
                )}
                {screenNotAssessable && !legacyScreen && (
                  <div role="status" className="rounded-md border border-amber-400/25 bg-amber-500/10 px-2.5 py-2 text-[11.5px] text-amber-100">
                    Not assessable with the available inputs; area is unknown, not zero.
                  </div>
                )}
                <div className="grid grid-cols-2 gap-x-2">
                  <Field label="Candidate pixel area" value={legacyScreen || screenArea == null ? 'Not assessed' : fmtArea(screenArea)} />
                  <Field label="Raw candidate patches" value={screenNotAssessable ? '—' : (screen.candidate_region_count ?? '—')} />
                  <Field label="Mapped area (≥ MMU)" value={screenNotAssessable || mappedArea == null ? 'Not assessed' : fmtArea(mappedArea)} />
                  <Field label="Mapped patches (≥ MMU)" value={screenNotAssessable ? '—' : (mappedRegionCount ?? '—')} />
                  <Field label="AOI share" value={legacyScreen || screen.share_of_aoi_pct == null ? '—' : `${fmtNum(screen.share_of_aoi_pct, 3)}%`} />
                  <Field label="Model score" value={screen.confidence_pct == null ? '—' : `${fmtNum(screen.confidence_pct, 1)}% · uncalibrated`} />
                </div>
                {belowMmuRegionCount > 0 && (
                  <p role="status" className="rounded-md border border-sky-400/25 bg-sky-500/10 px-2.5 py-2 text-[11px] text-sky-100">
                    {belowMmuRegionCount} candidate patches are below {fmtArea(screen.minimum_mapping_unit_sqm)} MMU; their pixel-level area and map locations remain visible, but they are not mapped-size findings.
                  </p>
                )}
                {(legacyScreen || screen.basis) && (
                  <p className="hint">{legacyScreen
                    ? (legacyZeroUnverifiable
                      ? 'The saved payload predates pixel-level reporting. Re-run the analysis for this AOI; no other AOI result will be substituted.'
                      : 'The saved payload predates raw pixel-level reporting; its area may omit sub-MMU patches. Re-run this AOI for a complete screen.')
                    : screen.basis}</p>
                )}
                <p className="text-[10.5px] text-amber-100/80">Screening only — not a legal finding. Model outputs are weak-label proxy predictions, not verified ground truth.</p>
                <button className="btn btn-sm" onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>
                  {legacyScreen ? 'Open analysis to rerun this AOI' : 'Open this AOI’s full analysis'}
                </button>
              </div>
            ) : aoiAnalysis ? (
              <div role="status" className="space-y-2">
                <p className="hint">The saved analysis for {aoi.name} has no screening payload. Re-run it to generate a result for this AOI; another AOI’s result is never substituted.</p>
                <button className="btn btn-sm" onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>Re-run this AOI’s analysis</button>
              </div>
            ) : screenError ? (
              <div role="status" className="text-[11.5px] text-amber-100">
                {screenError.friendly || screenError.message || 'The latest AOI screen could not be loaded.'}
                <div className="mt-2"><button className="btn btn-sm" onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>Open this AOI’s analysis</button></div>
              </div>
            ) : aoiAnalysisJob?.status === 'running' ? (
              <JobProgress job={aoiAnalysisJob} label="AOI screening" />
            ) : aoiAnalysisJob?.status === 'failed' ? (
              <div role="status" className="space-y-2">
                <p className="hint">The latest screen job failed for this AOI. No result is being shown.</p>
                <button className="btn btn-sm" onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>Retry this AOI’s analysis</button>
              </div>
            ) : (
              <div role="status" className="space-y-2">
                <p className="hint">No screening result has been generated for {aoi.name} yet. Run the full analysis for this AOI to get its own screen.</p>
                <button className="btn btn-sm" onClick={() => navigate(`/aoi-analysis?aoi=${aoi.id}`)}>Run this AOI’s analysis</button>
              </div>
            )}
          </Card>

          <Card title="Selected parcel">
            {selParcel ? (
              <div className="space-y-1">
                <Field label="Parcel" value={selParcel.external_id} />
                <Field label="Area" value={fmtArea(selParcel.area_sqm)} />
                <Field label="Village" value={selParcel.village} />
                <Field label="Status" value={String(selParcel.verification_status || '').replace(/_/g, ' ')} />
                {selParcel.is_demonstration && <span className="demo-banner inline-block mt-1">Demonstration geometry</span>}
                <a className="btn btn-sm mt-2" href={`/parcels?q=${encodeURIComponent(selParcel.external_id)}`}>Open in parcel intelligence</a>
              </div>
            ) : <p className="hint">Click a parcel polygon on the map.</p>}
          </Card>

          <Card title="Selected change region">
            {selChange ? (
              <div className="space-y-1">
                <Field label="Type" value={prettyType(selChange.change_type)} />
                <Field label="Area" value={fmtArea(selChange.area_sqm)} />
                <Field label="Confidence" value={Number(selChange.confidence).toFixed(3)} />
                <Field label="Period" value={`${fmtDate(selChange.earlier_date)} → ${fmtDate(selChange.later_date)}`} />
                <Field label="Status" value={String(selChange.status).replace(/_/g, ' ')} />
                {changeDetail?.confidence_factors && (
                  <div className="mt-2">
                    <div className="label">Confidence factors</div>
                    <ul className="text-[11px] space-y-0.5">
                      {Object.entries(changeDetail.confidence_factors)
                        .filter(([, v]) => typeof v !== 'object')
                        .map(([k, v]) => (
                          <li key={k} className="flex justify-between gap-2">
                            <span className="text-slate2-400">{k.replace(/_/g, ' ')}</span>
                            <span className="mono text-slate-200">{String(v)}</span>
                          </li>
                        ))}
                    </ul>
                  </div>
                )}
                {changeDetail?.intersecting_parcels?.length > 0 && (
                  <div className="mt-2">
                    <div className="label">Intersecting parcels</div>
                    <ul className="text-[11px] space-y-0.5">
                      {changeDetail.intersecting_parcels.slice(0, 6).map((p) => (
                        <li key={p.id} className="flex justify-between gap-2">
                          <span className="mono text-slate-200">{p.external_id}</span>
                          <span className="mono text-slate2-300">{fmtArea(p.overlap_sqm)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            ) : <p className="hint">Click a change polygon on the map.</p>}
          </Card>
        </div>
      </div>
    </div>
  )
}
