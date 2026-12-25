import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import MapView from '../components/MapView'
import { Card, Disclaimer, ErrorBox, JobProgress, Loading, PageHeader, useAsync } from '../components/ui'
import { endpoints, pollJob } from '../lib/api'
import { CLASS_COLORS, fmtArea, fmtDate, fmtDateTime, fmtNum } from '../lib/format'

function Metric({ label, value, detail, tone = 'text-white' }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value ${tone}`}>{value}</span>
      {detail && <span className="kpi-sub">{detail}</span>}
    </div>
  )
}

export default function AOIAnalysis() {
  const aois = useAsync(() => endpoints.aois(), [])
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedAoi = searchParams.get('aoi')
  const [aoiId, setAoiId] = useState(null)
  const selectedAoiRef = useRef(null)
  const [selectionError, setSelectionError] = useState(null)
  const [lookbackDays, setLookbackDays] = useState(365)
  const [maxCloud, setMaxCloud] = useState(35)
  const [job, setJob] = useState(null)
  const [storedAnalysis, setAnalysis] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    selectedAoiRef.current = aoiId
  }, [aoiId])

  useEffect(() => {
    if (!aois.data) return
    if (!requestedAoi) {
      setAoiId(null)
      setSelectionError(null)
      return
    }
    const requested = Number(requestedAoi)
    const match = Number.isInteger(requested)
      ? (aois.data.aois || []).find((item) => item.id === requested)
      : null
    if (!match) {
      setAoiId(null)
      setSelectionError(`AOI "${requestedAoi}" was not found. Select an AOI from the list or return to the map.`)
      return
    }
    setSelectionError(null)
    setAoiId(match.id)
  }, [aois.data, requestedAoi])

  const aoi = aois.data?.aois?.find((item) => item.id === aoiId) || null
  // A stale async response must never appear under a different selected AOI.
  const analysis = storedAnalysis?.aoi?.id === aoiId ? storedAnalysis : null

  useEffect(() => {
    if (!aoiId) return undefined
    let active = true
    setAnalysis(null)
    setJob(null)
    setLoadError(null)
    const acceptAnalysis = (latest) => {
      if (!active || !latest) return
      setJob(latest)
      if (latest.status !== 'completed') return
      if (Number(latest.result?.aoi?.id) !== Number(aoiId)) {
        setLoadError({ friendly: `The latest result does not belong to selected AOI ${aoiId}; mismatched results were not displayed.` })
        return
      }
      setAnalysis(latest.result)
      setJob(null)
    }
    endpoints.latestAoiAnalysis(aoiId).then(async (d) => {
      if (!active || !d.analysis) return
      const latest = d.analysis
      acceptAnalysis(latest)
      if (latest.status === 'running') {
        try {
          const final = await pollJob(latest.id, { onUpdate: (value) => active && setJob(value) })
          if (!active) return
          acceptAnalysis(final)
        } catch (e) {
          if (active) setLoadError(e)
        }
      }
    }).catch((e) => { if (active) setLoadError(e) })
    return () => { active = false }
  }, [aoiId])

  const selectAoi = (value) => {
    const parsed = value ? Number(value) : null
    const id = Number.isInteger(parsed) && parsed > 0 ? parsed : null
    selectedAoiRef.current = id
    setAoiId(id)
    setAnalysis(null)
    setJob(null)
    setLoadError(null)
    setSelectionError(null)
    if (id) setSearchParams({ aoi: String(id) })
    else setSearchParams({})
  }

  const runAnalysis = async () => {
    const targetAoiId = aoiId
    if (!targetAoiId) return
    selectedAoiRef.current = targetAoiId
    setBusy(true)
    setAnalysis(null)
    setLoadError(null)
    setJob(null)
    try {
      const started = await endpoints.runAoiAnalysis(targetAoiId, {
        lookback_days: Number(lookbackDays),
        max_cloud_pct: Number(maxCloud),
        confidence_threshold: 0.60,
        min_candidate_area_sqm: 500
      })
      const final = await pollJob(started.job_id, {
        onUpdate: (value) => {
          if (selectedAoiRef.current === targetAoiId) setJob(value)
        }
      })
      if (selectedAoiRef.current !== targetAoiId) return
      setJob(final)
      if (final.status === 'completed') {
        if (final.result?.aoi?.id === targetAoiId) setAnalysis(final.result)
        else setLoadError({ friendly: `The server returned an analysis for AOI ${final.result?.aoi?.id ?? 'unknown'}, but AOI ${targetAoiId} is selected. No mismatched result was displayed.` })
      }
    } catch (e) {
      if (selectedAoiRef.current === targetAoiId) setLoadError(e)
    } finally {
      setBusy(false)
    }
  }

  const currentClasses = useMemo(
    () => Object.values(analysis?.current_landcover?.classes || {})
      .sort((a, b) => Number(b.area_sqm) - Number(a.area_sqm)),
    [analysis]
  )
  const referenceClasses = analysis?.reference_landcover?.classes || []
  const screen = analysis?.encroachment_screen
  const candidateFeatures = screen?.candidate_features || []
  const screenArea = screen?.candidate_pixel_area_sqm ?? screen?.area_sqm
  const legacyScreen = Boolean(
    screen && !Object.prototype.hasOwnProperty.call(screen, 'candidate_pixel_area_sqm')
  )
  const legacyZeroUnverifiable = Boolean(
    legacyScreen && screen.area_sqm != null && Number(screen.area_sqm) === 0 &&
    Number(screen.candidate_region_count) === 0
  )
  const screenHasArea = !legacyScreen && screenArea !== null && screenArea !== undefined
  const mappedArea = screen?.mapped_area_sqm ?? screen?.area_sqm
  const mappedRegionCount = screen?.mapped_region_count ?? screen?.candidate_region_count
  const belowMmuRegionCount = screen?.below_minimum_mapping_unit_region_count ?? 0
  const noCandidatePatches = Boolean(
    screen && screen.status !== 'not_assessable' && screenHasArea &&
    Number(screenArea) === 0 && screen.candidate_region_count !== null &&
    screen.candidate_region_count !== undefined && Number(screen.candidate_region_count) === 0
  )
  const screenNotAssessable = Boolean(
    screen && (screen.status === 'not_assessable' || !screenHasArea)
  )
  const screenMissing = Boolean(analysis && !screen)

  return (
    <div className="space-y-4">
      <PageHeader
        title="AOI Intelligence"
        subtitle="Select or draw an AOI, then run the latest available Sentinel-2 ML classification, ESA WorldCover 2021 reference breakdown, and a transparent possible-conversion screen."
      >
        <select className="input !w-auto min-w-[240px]" value={aoiId || ''}
          onChange={(e) => selectAoi(e.target.value)} aria-label="Select AOI" disabled={aois.loading || busy}>
          <option value="">Select an AOI…</option>
          {(aois.data?.aois || []).map((item) => (
            <option key={item.id} value={item.id}>{item.name} · {item.area_ha} ha</option>
          ))}
        </select>
      </PageHeader>

      {/* Standing warning: this is deliberately not dismissible. */}
      <div className="rounded-md border border-amber-400/35 bg-amber-500/10 px-4 py-3">
        <div className="text-[12.5px] font-semibold text-amber-200">Screening candidate only — not a legal encroachment finding</div>
        <p className="text-[11.5px] text-amber-100/85 mt-1 leading-relaxed">
          The candidate area is built-up land-cover detected by the model over pixels labelled non-built-up by ESA WorldCover 2021
          (and, when available, newly built-up between two Sentinel-2 dates). It does not establish ownership, public-land status,
          a right-of-way, or illegality. Authoritative cadastral / public-land boundaries and field verification are required.
          The classifier is trained on weak-label proxies; its outputs are not verified ground truth and its scores are uncalibrated.
          The separate parcel workflow currently uses synthetic demonstration parcels; this screen has no cadastral boundary comparison.
        </p>
      </div>

      {aois.error && <ErrorBox error={aois.error} onRetry={aois.reload} />}
      {aois.loading && <Loading label="Loading AOIs…" />}
      {selectionError && <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-[12px] text-red-200">{selectionError}</div>}
      {loadError && <ErrorBox error={loadError} onRetry={() => aoiId && endpoints.latestAoiAnalysis(aoiId)
        .then((d) => {
          const result = d.analysis?.result
          if (Number(result?.aoi?.id) !== Number(aoiId)) {
            throw { friendly: `The latest result does not belong to selected AOI ${aoiId}; mismatched results were not displayed.` }
          }
          setAnalysis(result)
          setLoadError(null)
        }).catch(setLoadError)} />}

      <Card title="Run AOI analysis">
        <div className="grid grid-cols-1 md:grid-cols-[1fr_180px_180px_auto] gap-3 items-end">
          <div>
            <div className="label">Selected AOI</div>
            <div className="text-[12px] text-slate-200 py-2">
              {aoi ? `${aoi.name} · ${fmtArea(aoi.area_sqm)}` : 'Choose an AOI'}
            </div>
          </div>
          <div>
            <label className="label" htmlFor="aoi-lookback">Scene lookback</label>
            <select id="aoi-lookback" className="input" value={lookbackDays}
              onChange={(e) => setLookbackDays(Number(e.target.value))}>
              <option value={180}>180 days</option>
              <option value={365}>1 year</option>
              <option value={730}>2 years</option>
              <option value={1825}>5 years</option>
            </select>
          </div>
          <div>
            <label className="label" htmlFor="aoi-cloud">Max scene cloud %</label>
            <input id="aoi-cloud" type="number" className="input" min="0" max="100" value={maxCloud}
              onChange={(e) => setMaxCloud(Math.max(0, Math.min(100, Number(e.target.value))))} />
          </div>
          <button className="btn-primary" onClick={runAnalysis} disabled={!aoiId || busy}>
            {busy ? 'Analysing AOI…' : 'Run full AOI analysis'}
          </button>
        </div>
        <p className="hint mt-2">
          Uses the newest suitable scene in the selected window. If a second scene at least 30 days earlier is available,
          the report also checks recent built-up change. Job progress is reported by the backend.
        </p>
        {job && <div className="mt-3"><JobProgress job={job} label="AOI intelligence" /></div>}
      </Card>

      {analysis && (
        <>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
            <Metric label="AOI area" value={fmtArea(analysis.aoi?.area_sqm)} detail={analysis.aoi?.boundary_kind?.replace(/_/g, ' ')} />
            <Metric label="Latest scene" value={fmtDate(analysis.current_landcover?.observation_date)}
              detail={`${analysis.current_landcover?.item_id || 'Sentinel-2 L2A'} · ${analysis.current_landcover?.cloud_cover_pct == null ? 'cloud n/a' : `${fmtNum(analysis.current_landcover.cloud_cover_pct, 1)}% cloud`}`} />
            <Metric label="Candidate pixel area" value={screenHasArea ? fmtArea(screenArea) : 'Not assessed'}
              detail={screenMissing ? 'No screening result stored — rerun analysis'
                : legacyZeroUnverifiable ? 'Legacy result; rerun to verify the pixel-level zero'
                  : legacyScreen ? 'Legacy result; rerun for a raw pixel total'
                    : noCandidatePatches ? 'No candidate pixels detected'
                    : screenNotAssessable ? 'Required reference / temporal data unavailable'
                    : belowMmuRegionCount > 0
                      ? `${fmtNum(screen?.candidate_pixel_count, 0)} pixels; ${belowMmuRegionCount} patches below ${fmtArea(screen?.minimum_mapping_unit_sqm)} mapping unit`
                      : screen?.share_of_aoi_pct == null ? screen?.status : `${fmtNum(screen.share_of_aoi_pct, 3)}% of AOI`}
              tone="text-amber-300" />
            <Metric label="Model score on candidates" value={screen?.confidence_pct == null ? '—' : `${fmtNum(screen.confidence_pct, 1)}%`}
              detail={noCandidatePatches ? 'No candidate pixels to score'
                : 'Mean uncalibrated classifier score; not legal probability'} tone="text-amber-200" />
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-5 gap-4">
            <div className="xl:col-span-3">
              <Card title={`Possible conversion map · ${candidateFeatures.length} region${candidateFeatures.length === 1 ? '' : 's'} shown`} bodyClass="p-0">
                {aoi ? <MapView aoi={aoi} changes={candidateFeatures} fitTo={aoi.geometry} height={520} />
                  : <p className="hint p-4">AOI geometry is unavailable.</p>}
                {noCandidatePatches && (
                  <div role="status" className="border-t border-white/5 px-4 py-3 text-[11.5px] text-slate2-300">
                    No candidate polygons to display for {analysis.aoi?.name || 'this AOI'}: the completed screen returned 0 candidate pixels and {fmtArea(screenArea)}.
                    This is a screening result, not proof that no encroachment exists.
                  </div>
                )}
                {legacyScreen && (
                  <div role="status" className="border-t border-white/5 px-4 py-3 text-[11.5px] text-amber-200">
                    {legacyZeroUnverifiable
                      ? 'This saved screen predates pixel-level totals. Its reported zero cannot confirm an empty candidate mask because sub-MMU patches may have been filtered. Re-run the analysis for this AOI to verify it.'
                      : 'This saved screen predates pixel-level totals, so its area may omit patches below the mapping unit. Re-run the analysis for this AOI to refresh the raw screen total.'}
                  </div>
                )}
                {screenNotAssessable && !legacyScreen && (
                  <div role="status" className="border-t border-white/5 px-4 py-3 text-[11.5px] text-amber-200">
                    The selected AOI could not be screened with the available reference / temporal inputs; no zero or positive finding is inferred.
                  </div>
                )}
                {screenMissing && (
                  <div role="status" className="border-t border-white/5 px-4 py-3 text-[11.5px] text-amber-200">
                    This saved analysis has no screening result. Re-run the full analysis for this AOI to generate one.
                  </div>
                )}
              </Card>
            </div>
            <div className="xl:col-span-2 space-y-4">
              <Card title={`Possible built-up conversion screening · ${analysis.aoi?.name || 'selected AOI'}`}>
                <div className="space-y-1">
                  <div className="text-[13px] font-semibold text-amber-200">
                    {screen?.label || (screen ? 'Possible built-up conversion screening' : 'Screen result unavailable')}
                  </div>
                  <div className="hint mt-1">
                    {legacyScreen
                      ? (legacyZeroUnverifiable
                        ? 'This saved screen predates pixel-level totals. Its reported zero cannot distinguish a genuinely empty mask from patches previously dropped below the minimum mapping unit. Re-run the analysis for this AOI to verify.'
                        : 'This saved screen predates raw pixel-level totals, so its area may omit patches below the minimum mapping unit. Re-run this AOI for a complete candidate-pixel total.')
                      : screen?.basis || (screenMissing
                        ? 'This analysis result does not contain an encroachment_screen payload. Run the analysis again to create an AOI-specific screen.'
                        : screenNotAssessable
                          ? 'Required reference or temporal inputs were not available; the area is unknown, not zero.'
                          : 'No screening result is available for this analysis.')}
                  </div>
                  {noCandidatePatches && (
                    <div role="status" className="mt-2 rounded-md border border-emerald-400/25 bg-emerald-500/10 px-3 py-2.5">
                      <div className="text-[12px] font-semibold text-emerald-200">No candidate patches detected for this AOI</div>
                      <p className="hint mt-1">
                        The screen completed and returned {fmtArea(screen.area_sqm)}, 0 candidate patches, and 0.000% of this AOI.
                        This means no pixels met the available screening criteria; it is not proof of absence or a legal finding.
                      </p>
                    </div>
                  )}
                  {screenNotAssessable && !legacyScreen && (
                    <div role="status" className="mt-2 rounded-md border border-amber-400/25 bg-amber-500/10 px-3 py-2.5 text-[11.5px] text-amber-100">
                      Not assessable from the available inputs. No zero-candidate result is inferred.
                    </div>
                  )}
                  {screenMissing && (
                    <div role="status" className="mt-2 rounded-md border border-amber-400/25 bg-amber-500/10 px-3 py-2.5 text-[11.5px] text-amber-100">
                      The stored analysis has no screening payload. Run the full analysis again for this AOI; results from other AOIs are not reused.
                    </div>
                  )}
                  <div className="grid grid-cols-2 gap-x-3 mt-2">
                    <div className="py-1"><div className="label">Candidate pixel area</div><div className="text-[12.5px] text-white mono">{screenHasArea ? fmtArea(screenArea) : '—'}</div></div>
                    <div className="py-1"><div className="label">Raw candidate patches</div><div className="text-[12.5px] text-white mono">{screenNotAssessable ? '—' : (screen?.candidate_region_count ?? '—')}</div></div>
                    <div className="py-1"><div className="label">Mapped area (≥ MMU)</div><div className="text-[12.5px] text-white mono">{screenNotAssessable || mappedArea == null ? '—' : fmtArea(mappedArea)}</div></div>
                    <div className="py-1"><div className="label">Mapped patches (≥ MMU)</div><div className="text-[12.5px] text-white mono">{screenNotAssessable ? '—' : (mappedRegionCount ?? '—')}</div></div>
                    <div className="py-1"><div className="label">AOI share</div><div className="text-[12.5px] text-white mono">{legacyScreen || screen?.share_of_aoi_pct == null ? '—' : `${fmtNum(screen.share_of_aoi_pct, 3)}%`}</div></div>
                    <div className="py-1"><div className="label">Comparison coverage</div><div className="text-[12.5px] text-white mono">{screen?.comparison_coverage_pct == null ? '—' : `${fmtNum(screen.comparison_coverage_pct, 1)}%`}</div></div>
                  </div>
                  {belowMmuRegionCount > 0 && (
                    <div role="status" className="mt-2 rounded-md border border-sky-400/25 bg-sky-500/10 px-3 py-2 text-[11.5px] text-sky-100">
                      {belowMmuRegionCount} candidate patches are below the {fmtArea(screen?.minimum_mapping_unit_sqm)} minimum mapping unit.
                      Their pixel area and locations stay visible above, but they are not counted as mapped-size patches or individual buildings.
                    </div>
                  )}
                  <div className="text-[11px] text-slate2-300 mt-2">
                    Confidence score: <span className="mono text-slate-100">{screen?.mean_classifier_confidence == null ? '—' : fmtNum(screen.mean_classifier_confidence, 3)}</span>
                    {screen?.mean_classifier_confidence == null
                      ? (noCandidatePatches ? ' — no candidate pixels to score.' : ' — unavailable for this result.')
                      : ` — ${screen?.confidence_definition || 'Uncalibrated model score; not a probability of legal encroachment.'}`}
                  </div>
                  {screen?.baseline_classes?.length > 0 && (
                    <div className="mt-3">
                      <div className="label">ESA 2021 reference classes under candidates</div>
                      <div className="flex flex-wrap gap-1.5 mt-1">
                        {screen.baseline_classes.map((item) => (
                          <span key={item.class_id} className="badge-grey">{item.name} · {fmtArea(item.area_sqm)}</span>
                        ))}
                      </div>
                    </div>
                  )}
                  {screen?.map_features_truncated && <p className="hint mt-2">Map displays the largest regions only; totals include all mapped patches.</p>}
                </div>
              </Card>

              <Card title="Coverage & dates">
                <div className="grid grid-cols-2 gap-x-3">
                  <div className="py-1"><div className="label">Scene footprint in AOI</div><div className="mono text-[12px]">{fmtNum(analysis.coverage?.scene_footprint_pct_of_aoi, 1)}%</div></div>
                  <div className="py-1"><div className="label">Cloud-free Sentinel pixels</div><div className="mono text-[12px]">{fmtNum(analysis.coverage?.valid_sentinel_pct_of_aoi, 1)}%</div></div>
                  <div className="py-1"><div className="label">WorldCover reference coverage</div><div className="mono text-[12px]">{fmtNum(analysis.reference_landcover?.coverage_pct, 1)}%</div></div>
                  <div className="py-1"><div className="label">Working pixel size</div><div className="mono text-[12px]">{fmtNum(analysis.current_landcover?.pixel_size_m, 1)} m</div></div>
                </div>
                {analysis.temporal_comparison && (
                  <p className="hint mt-2">Temporal pair: {fmtDate(analysis.temporal_comparison.earlier_date)} → {fmtDate(analysis.temporal_comparison.latest_date)} · {analysis.temporal_comparison.separation_days} days.</p>
                )}
              </Card>
            </div>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <Card title={`Latest Sentinel-2 ML classes · ${analysis.current_landcover?.model_version || 'active model'}`} bodyClass="p-0">
              {currentClasses.length ? (
                <div className="overflow-x-auto">
                  <table className="table">
                    <thead><tr><th>Class</th><th className="text-right">Area</th><th className="text-right">Share*</th><th className="text-right">Mean model score</th></tr></thead>
                    <tbody>{currentClasses.map((row) => (
                      <tr key={row.class_id}>
                        <td><span className="inline-flex items-center gap-2"><span className="h-2 w-2 rounded-sm" style={{ background: CLASS_COLORS[row.class_id] || '#94a3b8' }} />{row.name}</span></td>
                        <td className="text-right mono">{fmtArea(row.area_sqm)}</td>
                        <td className="text-right mono">{fmtNum(row.share_pct, 2)}%</td>
                        <td className="text-right mono">{fmtNum(row.mean_confidence, 3)}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              ) : <p className="hint p-4">No valid classified pixels in this scene.</p>}
              <p className="hint px-4 py-2">* Share of valid, cloud-masked classified pixels. Model scores are uncalibrated and model validation uses weak-label proxies.</p>
            </Card>

            <Card title="ESA WorldCover 2021 · reference classes" bodyClass="p-0">
              {analysis.reference_landcover?.available && referenceClasses.length ? (
                <div className="overflow-x-auto">
                  <table className="table">
                    <thead><tr><th>Reference class</th><th className="text-right">Area</th><th className="text-right">Share*</th></tr></thead>
                    <tbody>{referenceClasses.map((row) => (
                      <tr key={row.class_id}>
                        <td><span className="inline-flex items-center gap-2"><span className="h-2 w-2 rounded-sm" style={{ background: row.color }} />{row.name}</span></td>
                        <td className="text-right mono">{fmtArea(row.area_sqm)}</td>
                        <td className="text-right mono">{fmtNum(row.share_pct, 2)}%</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              ) : <p className="hint p-4">WorldCover reference unavailable for this AOI. Current ML classes remain available; conversion screen may be limited.</p>}
              <p className="hint px-4 py-2">* Share of WorldCover pixels available on its metric analysis grid ({analysis.reference_landcover?.analysis_resolution_m || '—'} m). Tree cover, water and vegetation are separate here; roads are not.</p>
            </Card>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
            <Card title="Road reference">
              <div className="label">U-TRACE ML Road class</div>
              <div className="text-[15px] font-semibold text-white">
                {analysis.current_landcover?.classes?.Road ? fmtArea(analysis.current_landcover.classes.Road.area_sqm) : '—'}
              </div>
              <div className="hint">Mean model score {fmtNum(analysis.current_landcover?.classes?.Road?.mean_confidence, 3)} · spatial holdout F1 0.513</div>
              <div className="border-t border-white/5 mt-3 pt-2">
                <div className="label">OpenStreetMap centerline length</div>
                <div className="text-[13px] text-white mono">
                  {analysis.road_network_reference?.centerline_length_km == null ? 'Unavailable' : `${fmtNum(analysis.road_network_reference.centerline_length_km, 3)} km`}
                </div>
                <p className="hint mt-1">{analysis.road_network_reference?.note || 'OSM is a reference layer, not surveyed truth.'}</p>
              </div>
            </Card>

            <Card title="Scene and model provenance">
              <div className="text-[11.5px] space-y-1 text-slate2-300">
                <div>Scene: <span className="mono text-slate-100">{analysis.current_landcover?.item_id}</span></div>
                <div>Acquired: <span className="text-slate-100">{fmtDateTime(analysis.current_landcover?.observation_date)}</span></div>
                <div>Model: <span className="mono text-slate-100">{analysis.current_landcover?.model_version}</span> · {analysis.current_landcover?.algorithm}</div>
                <div>Features: <span className="mono text-slate-100">{(analysis.current_landcover?.features || []).join(', ')}</span></div>
                <div>Reference tile(s): <span className="mono text-slate-100">{(analysis.reference_landcover?.tiles || []).join(', ') || '—'}</span></div>
                <div>Generated: <span className="text-slate-100">{fmtDateTime(analysis.generated_at)}</span></div>
              </div>
            </Card>

            <Card title="Source attribution">
              <p className="hint">{analysis.reference_landcover?.attribution}</p>
              <p className="hint mt-2">{analysis.road_network_reference?.attribution || '© OpenStreetMap contributors'} · ODbL 1.0</p>
              <p className="hint mt-2">Sentinel-2 L2A via AWS Earth Search STAC · Contains modified Copernicus Sentinel data.</p>
              <p className="hint mt-2">ESA WorldCover licence: {analysis.reference_landcover?.license || 'CC BY 4.0'}.</p>
            </Card>
          </div>

          <Card title="Limitations — always apply">
            <ul className="text-[11.5px] text-amber-100/90 space-y-1.5 list-disc pl-4">
              {(analysis.warnings || []).map((warning, i) => <li key={i}>{warning}</li>)}
            </ul>
            <div className="mt-3">
              <Disclaimer>
                Confidence shown is the model's uncalibrated class score. It is not a confidence interval, not a probability of illegality,
                and not a substitute for official boundaries, title/ownership records or field inspection.
              </Disclaimer>
            </div>
          </Card>
        </>
      )}

      {!aoiId && !aois.loading && (
        <Card title="Choose the AOI to analyse">
          <p className="hint">No AOI is preselected. Choose a user-created, drawn, or available study AOI from the list. Only the selected geometry will be analysed; results from other AOIs are not reused.</p>
        </Card>
      )}
      {aoiId && !analysis && !busy && !job && !aois.loading && (
        <Card title={`No analysis for ${aoi?.name || 'this AOI'} yet`}>
          <p className="hint">Run the full analysis for this selected AOI. Its latest suitable Sentinel-2 scene, WorldCover 2021 reference and possible built-up conversion candidates will be calculated for this AOI only.</p>
        </Card>
      )}
    </div>
  )
}
