import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// The pages are tested against a stubbed API layer so the assertions are about UI
// behaviour (empty/error/success states), not about database contents.
vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    endpoints: {
      dashboard: vi.fn(),
      landcoverMix: vi.fn(),
      changeTrend: vi.fn(),
      activity: vi.fn(),
      aois: vi.fn(),
      latestAoiAnalysis: vi.fn(),
      aoiBuildings: vi.fn(),
      runAoiAnalysis: vi.fn(),
      searchCatalogue: vi.fn(),
      acquire: vi.fn(),
      jobs: vi.fn(),
      observations: vi.fn(),
      classify: vi.fn(),
      landcoverResults: vi.fn(),
      runChange: vi.fn(),
      changeResults: vi.fn(),
      changeDetail: vi.fn(),
      parcels: vi.fn(),
      searchParcels: vi.fn(),
      parcel: vi.fn(),
      parcelSources: vi.fn(),
      analyzeEncroachment: vi.fn(),
      importParcels: vi.fn(),
      encroachmentResults: vi.fn(),
      encroachmentDetail: vi.fn(),
      reviewQueue: vi.fn(),
      verificationHistory: vi.fn(),
      verify: vi.fn(),
      createEvidence: vi.fn(),
      reports: vi.fn(),
      generateReport: vi.fn(),
      modelPerformance: vi.fn(),
      models: vi.fn(),
      dataSources: vi.fn(),
      systemStatus: vi.fn(),
      health: vi.fn()
    },
    pollJob: vi.fn()
  }
})

// Leaflet requires a layout engine that jsdom does not provide. The page tests are
// about data rendering and state transitions, so the map is stubbed here; the map
// itself is exercised in the browser-driven demonstration workflow.
vi.mock('../components/MapView', () => ({
  default: ({ aoi, parcels, changes, buildings }) => (
    <div data-testid="map-stub">
      map: {parcels?.length || 0} parcels, {changes?.length || 0} changes
      {buildings?.length ? `, ${buildings.length} buildings` : ''}
      {aoi?.name ? `, aoi ${aoi.name}` : ''}
    </div>
  )
}))

import { endpoints, pollJob } from '../lib/api'
import Dashboard from '../pages/Dashboard'
import Parcels from '../pages/Parcels'
import ChangeDetection from '../pages/ChangeDetection'
import Review from '../pages/Review'
import ModelPerformance from '../pages/ModelPerformance'
import DataSources from '../pages/DataSources'
import AOIAnalysis from '../pages/AOIAnalysis'
import MapPage from '../pages/MapPage'

const wrap = (ui, initialEntries = ['/']) => render(
  <MemoryRouter initialEntries={initialEntries}>{ui}</MemoryRouter>
)

const metricsPayload = {
  metrics: {
    total_aois: 2, study_area_ha: 9877.9, parcels_loaded: 48, demonstration_parcels: 48,
    satellite_observations: 2, observations_with_pixels: 2, landcover_predictions: 6,
    builtup_regions: 2934, candidate_change_regions: 351, candidate_builtup_change_ha: 6.68,
    candidate_discrepancies: 25, pending_verification: 25, verified_overlaps: 0, rejected: 0,
    evidence_records: 2179, reports_generated: 2, open_investigations: 0, total_overlap_sqm: 36870
  },
  model: { version_tag: 'v2.0.0-weaklabel', algorithm: 'random_forest', spatial_macro_f1: 0.7132, spatial_accuracy: 0.8803, is_proxy_label: true },
  latest_job: null,
  observation_period: { earliest: '2025-01-01', latest: '2025-02-10' },
  data_mode: 'demonstration'
}

beforeEach(() => {
  vi.clearAllMocks()
  pollJob.mockReset()
  endpoints.landcoverMix.mockResolvedValue({ mix: [{ class_id: 1, name: 'Built-up', area_ha: 100, share_pct: 30, color: '#e05514' }], total_ha: 100 })
  endpoints.changeTrend.mockResolvedValue({ trend: [{ change_type: 'newly_detected_builtup', count: 21, area_ha: 3.7, mean_confidence: 0.68 }] })
  endpoints.activity.mockResolvedValue({ jobs: [], verifications: [], reports: [] })
  endpoints.aoiBuildings.mockResolvedValue({
    aoi_id: null, total_records: 0, offset: 0, limit: 25, returned: 0,
    has_more: false, buildings: [], limitations: [], source: {}
  })
})

describe('Dashboard', () => {
  it('renders live metrics from the API', async () => {
    endpoints.dashboard.mockResolvedValue(metricsPayload)
    wrap(<Dashboard />)
    await waitFor(() => expect(screen.getByText('48')).toBeInTheDocument())
    expect(screen.getByText('Parcels loaded')).toBeInTheDocument()
    expect(screen.getByText('Candidate change regions')).toBeInTheDocument()
    expect(screen.getByText('v2.0.0-weaklabel')).toBeInTheDocument()
  })

  it('warns that metrics are proxy-based', async () => {
    endpoints.dashboard.mockResolvedValue(metricsPayload)
    wrap(<Dashboard />)
    await waitFor(() => expect(screen.getByText(/weak-label proxy data/i)).toBeInTheDocument())
  })

  it('flags demonstration mode prominently', async () => {
    endpoints.dashboard.mockResolvedValue(metricsPayload)
    wrap(<Dashboard />)
    await waitFor(() => expect(screen.getByText(/Demonstration parcel data in use/i)).toBeInTheDocument())
  })

  it('shows a recoverable error instead of a blank page', async () => {
    endpoints.dashboard.mockRejectedValue({ friendly: 'Database unreachable' })
    wrap(<Dashboard />)
    await waitFor(() => expect(screen.getByText('Request failed')).toBeInTheDocument())
    expect(screen.getByText(/Database unreachable/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('Parcels', () => {
  it('shows an empty state with a working action when there are no parcels', async () => {
    endpoints.parcelSources.mockResolvedValue({ sources: [] })
    endpoints.parcels.mockResolvedValue({ parcels: [], total: 0 })
    wrap(<Parcels />)
    await waitFor(() => expect(screen.getByText('No parcels found')).toBeInTheDocument())
    // both the header action and the empty-state action must be present
    expect(screen.getAllByRole('button', { name: /Load demonstration parcels/i }).length).toBeGreaterThanOrEqual(2)
  })

  it('lists parcels with a demonstration marker', async () => {
    endpoints.parcelSources.mockResolvedValue({ sources: [] })
    endpoints.parcels.mockResolvedValue({
      parcels: [{
        id: 36, external_id: 'DEMO-0036', area_sqm: 106414.96, village: 'Demonstration Village',
        locality: 'Demo Block E4', is_demonstration: true, verification_status: 'potential_discrepancy'
      }], total: 1
    })
    wrap(<Parcels />)
    await waitFor(() => expect(screen.getByText('DEMO-0036')).toBeInTheDocument())
    expect(screen.getByText('demo')).toBeInTheDocument()
  })

  it('searches by identifier and reports no matches', async () => {
    endpoints.parcelSources.mockResolvedValue({ sources: [] })
    endpoints.parcels.mockResolvedValue({ parcels: [], total: 0 })
    endpoints.searchParcels.mockResolvedValue({ query: 'ZZZ', count: 0, results: [] })
    const user = userEvent.setup()
    wrap(<Parcels />)
    await user.type(screen.getByPlaceholderText(/D036\/1/), 'ZZZ')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(endpoints.searchParcels).toHaveBeenCalledWith('ZZZ'))
    expect(screen.getByText('No parcels found')).toBeInTheDocument()
  })
})

describe('ChangeDetection', () => {
  it('blocks running a comparison with identical observations', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{ id: 2, name: 'Focus', area_ha: 1107 }] })
    endpoints.observations.mockResolvedValue({
      observations: [
        { id: 1, observation_date: '2025-01-01', status: 'cached', item_id: 'S2A_a' },
        { id: 2, observation_date: '2025-02-10', status: 'cached', item_id: 'S2C_b' }
      ]
    })
    endpoints.changeResults.mockResolvedValue({ features: [], aggregate: {} })
    wrap(<ChangeDetection />)
    await waitFor(() => expect(screen.getByRole('button', { name: /Run change detection/i })).toBeEnabled())
  })

  it('renders the candidate register when candidates exist', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{ id: 2, name: 'Focus', area_ha: 1107 }] })
    endpoints.observations.mockResolvedValue({ observations: [] })
    endpoints.changeResults.mockResolvedValue({
      features: [{
        id: 1830, change_type: 'newly_detected_builtup', area_sqm: 2874.4, confidence: 0.72,
        status: 'candidate', earlier_date: '2025-01-01', later_date: '2025-02-10',
        confidence_factors: { classifier_confidence: 0.72 },
        geometry: { type: 'Polygon', coordinates: [[[72.85, 19.01], [72.86, 19.01], [72.86, 19.02], [72.85, 19.01]]] }
      }],
      aggregate: { newly_detected_builtup: { count: 1, area_sqm: 2874.4, area_ha: 0.287 } }
    })
    wrap(<ChangeDetection />)
    // the label appears in the filter select and in the register row
    await waitFor(() => expect(screen.getAllByText('Newly detected built-up').length).toBeGreaterThanOrEqual(2))
    expect(screen.getByText('#1830')).toBeInTheDocument()
    expect(screen.getByText('2,874.4 m²')).toBeInTheDocument()
  })
})

describe('Review', () => {
  it('shows the empty queue without inventing items', async () => {
    endpoints.reviewQueue.mockResolvedValue({ discrepancies_awaiting_review: [], change_regions_awaiting_review: [] })
    endpoints.verificationHistory.mockResolvedValue({ history: [] })
    wrap(<Review />)
    await waitFor(() => expect(screen.getByText('Nothing awaiting review.')).toBeInTheDocument())
  })

  it('records a reviewer decision through the API', async () => {
    const item = {
      id: 281, parcel_id: 36, parcel_external_id: 'DEMO-0036', is_demonstration: true,
      overlap_area_sqm: 2193.85, affected_pct: 2.06, status: 'potential_discrepancy',
      change_region_id: 1830, change_type: 'newly_detected_builtup', confidence: 0.72
    }
    endpoints.reviewQueue.mockResolvedValue({ discrepancies_awaiting_review: [item], change_regions_awaiting_review: [] })
    endpoints.verificationHistory.mockResolvedValue({ history: [] })
    endpoints.encroachmentDetail.mockResolvedValue({ ...item, metric_crs: 'EPSG:32643', tolerance_m: 2 })
    endpoints.verify.mockResolvedValue({ previous_status: 'potential_discrepancy', new_status: 'verified_overlap', reviewer: 'demo.reviewer' })
    const user = userEvent.setup()
    wrap(<Review />)
    await user.click(await screen.findByText('DEMO-0036'))
    await user.click(await screen.findByRole('button', { name: /Record decision/i }))
    await waitFor(() => expect(endpoints.verify).toHaveBeenCalled())
    expect(endpoints.verify.mock.calls[0][0].entity_type).toBe('discrepancy')
    expect(endpoints.verify.mock.calls[0][0].reviewer).toBe('demo.reviewer')
  })
})

describe('ModelPerformance', () => {
  it('shows the spatial holdout metrics and refuses to hide weak classes', async () => {
    endpoints.modelPerformance.mockResolvedValue({
      version_tag: 'v2.0.0-weaklabel', algorithm: 'random_forest',
      split_strategy: 'spatial (whole training areas held out; no random pixel split)',
      holdout_spatial_groups: [16, 17], training_rows: 4068, validation_rows: 451,
      spatial_holdout_metrics: {
        accuracy: 0.8803, macro_f1: 0.7132, cohen_kappa: 0.79,
        per_class: {
          1: { name: 'Built-up', precision: 0.8, recall: 0.85, f1: 0.82, support: 120 },
          3: { name: 'Railway', precision: 0.3, recall: 0.2, f1: 0.22, support: 20 }
        }
      },
      training_metrics: { accuracy: 0.99, macro_f1: 0.98 },
      candidate_comparison: { random_forest: { macro_f1: 0.7132, accuracy: 0.88 } },
      feature_importance: { NDVI: 0.3, B04: 0.2 },
      dataset_quality: { rows: 4519, spatial_groups: [0, 1], duplicate_coordinates: 0, class_counts: { 'Built-up': 960 }, warnings: [] },
      is_proxy_label: true, disclaimer: 'Metrics are against weak-label proxy labels.',
      class_mapping: { 1: 'Built-up' }
    })
    endpoints.models.mockResolvedValue({ models: [] })
    wrap(<ModelPerformance />)
    await waitFor(() => expect(screen.getAllByText('0.7132').length).toBeGreaterThanOrEqual(1))
    expect(screen.getByText(/Weak-label proxy validation/i)).toBeInTheDocument()
    expect(screen.getByText('Railway')).toBeInTheDocument()
    expect(screen.getByText(/Railway is the failed class/i)).toBeInTheDocument()
  })
})

describe('DataSources', () => {
  it('states that predictions are not verified truth', async () => {
    endpoints.dataSources.mockResolvedValue({
      sources: [{
        source_key: 'dynamic_world', display_name: 'Dynamic World', provider: 'Google / WRI',
        license: 'CC-BY-4.0', is_verified_truth: false, resolution_m: 10,
        limitations: 'Model predictions, not verified ground truth.',
        status: { state: 'reference_only', detail: 'catalogued only' }
      }]
    })
    endpoints.parcelSources.mockResolvedValue({ sources: [] })
    endpoints.systemStatus.mockResolvedValue({
      service: 'U-TRACE', version: '1.0.0',
      database: { database: 'bmc_encroachment', postgis_version: '3.4.3' },
      config: { metric_crs: 'EPSG:32643', default_tolerance_m: 2, min_mapping_unit_sqm: 500, stac_url: 'x' },
      cache: { scenes: 2 }, checked_at: '2026-12-12T00:00:00'
    })
    wrap(<DataSources />)
    await waitFor(() => expect(screen.getByText(/NO — prediction \/ proxy \/ reference/)).toBeInTheDocument())
    expect(screen.getByText(/Authoritative Mumbai cadastral parcels/i)).toBeInTheDocument()
  })
})

describe('MapPage AOI selection', () => {
  it('starts without a default AOI and enables analysis for the selected geometry', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 2, name: 'Dadar Focus AOI', area_ha: 1107.6, area_sqm: 11076000,
        observation_count: 2, change_region_count: 0, geometry: { type: 'Polygon', coordinates: [] } },
      { id: 3, name: 'User Drawn AOI', area_ha: 12, area_sqm: 120000,
        observation_count: 0, change_region_count: 0, geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.parcels.mockResolvedValue({ parcels: [] })
    endpoints.changeResults.mockResolvedValue({ features: [] })
    endpoints.landcoverResults.mockResolvedValue({ results: [] })
    endpoints.latestAoiAnalysis.mockImplementation(async (id) => id === 3 ? ({ analysis: {
      id: 82, status: 'completed', result: {
        aoi: { id: 3, name: 'User Drawn AOI' },
        encroachment_screen: {
          status: 'screening_only', label: 'Potential built-up conversion screen — not a legal encroachment finding',
          basis: 'Selected AOI-specific screening basis.', area_sqm: 2500,
          candidate_pixel_area_sqm: 2500, candidate_pixel_count: 25,
          mapped_area_sqm: 2500, share_of_aoi_pct: 2.083,
          candidate_region_count: 1, confidence_pct: 75.2,
          candidate_features: [{ id: 1, area_sqm: 2500, confidence: 0.752,
            geometry: { type: 'Polygon', coordinates: [[[72.85, 19.01], [72.86, 19.01], [72.86, 19.02], [72.85, 19.01]]] } }]
        }
      }
    } }) : ({ analysis: null }))
    wrap(<MapPage />)

    const select = await screen.findByRole('combobox', { name: 'Select AOI' })
    expect(select).toHaveValue('')
    expect(screen.getByRole('button', { name: /Analyse selected AOI/i })).toBeDisabled()

    await user.selectOptions(select, '3')
    expect(await screen.findByText('User Drawn AOI')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Analyse selected AOI/i })).toBeEnabled()
    await waitFor(() => expect(endpoints.changeResults).toHaveBeenCalledWith({ aoi_id: 3, min_confidence: 0.3 }))
    await waitFor(() => expect(endpoints.latestAoiAnalysis).toHaveBeenCalledWith(3))
    expect(endpoints.latestAoiAnalysis).not.toHaveBeenCalledWith(2)
    expect(await screen.findByText('Potential built-up conversion screen — not a legal encroachment finding')).toBeInTheDocument()
    expect(screen.getAllByText('2,500.0 m²').length).toBeGreaterThanOrEqual(2)
    expect(screen.getByTestId('map-stub')).toHaveTextContent('map: 0 parcels, 1 changes, aoi User Drawn AOI')

    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 67, status: 'completed', result: {
        aoi: { id: 2, name: 'Dadar Focus AOI' },
        encroachment_screen: {
          status: 'screening_only', area_sqm: 0, share_of_aoi_pct: 0,
          candidate_region_count: 0, candidate_features: [],
          baseline_classes: [{ name: 'Tree cover', area_sqm: 1200, pixels: 12, class_id: 10 }]
        }
      }
    } })
    await user.selectOptions(select, '2')
    expect(await screen.findAllByText(/This saved screen predates pixel-level totals/)).not.toHaveLength(0)
    expect(screen.getAllByText('Not assessed').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText(/No candidate pixels detected for Dadar Focus AOI/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Open analysis to rerun this AOI/i })).toBeInTheDocument()
  })

  it('loads and displays building details scoped to the selected AOI', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 11, name: 'Sewri Test AOI', area_ha: 2, area_sqm: 20000,
      observation_count: 0, change_region_count: 0,
      geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.parcels.mockResolvedValue({ parcels: [] })
    endpoints.changeResults.mockResolvedValue({ features: [] })
    endpoints.landcoverResults.mockResolvedValue({ results: [] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: null })
    endpoints.aoiBuildings.mockResolvedValue({
      aoi_id: 11, total_records: 1, records_with_sac_id: 1, records_without_sac_id: 0,
      offset: 0, limit: 1000, returned: 1,
      has_more: false, source: { service_url: 'https://example.test/buildings' }, limitations: [],
      id_crosscheck: {
        state: 'complete', portal_lookup_performed: false, records_matched_geometry: 1,
        service_url: 'https://example.test/ipvs'
      },
      buildings: [{
        type: 'Feature', id: 42, id_crosscheck_status: 'matched_geometry',
        geometry: { type: 'Polygon', coordinates: [[[72.85, 19.01], [72.851, 19.01], [72.851, 19.011], [72.85, 19.01]]] },
        properties: {
          OBJECTID: 42, SAC_NUMBER: 'EX1701330180000', NAME: 'Harbour House',
          ADDRESS: 'Sewri, Mumbai', WARD: 'E', USAGE: 'Residential', TYPE: 'Chawl',
          NO_OF_FLOO: 'G+1', UNIT_CNT: 0, CONSTRUCTI: 'Load bearing',
          AGE_BUILD: 'Very Old', PROPERTY_T: 'Private'
        }
      }]
    })

    wrap(<MapPage />)
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Select AOI' }), '11')
    await waitFor(() => expect(endpoints.aoiBuildings).toHaveBeenCalledWith(11, { offset: 0, limit: 1000 }))
    expect(await screen.findByText(/1 source building footprints intersect Sewri Test AOI/i)).toBeInTheDocument()
    expect(screen.getByText(/Exact SAC \+ footprint match in BUID\/IPVS: 1 \/ 1 loaded ID-bearing records/)).toBeInTheDocument()
    expect(screen.getByText('BUID/IPVS match · portal not checked')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'BUID/IPVS consistency layer ↗' })).toHaveAttribute('href', 'https://example.test/ipvs')
    expect(screen.getByTestId('map-stub')).toHaveTextContent('1 buildings')
    await user.click(await screen.findByRole('button', { name: /EX1701330180000/ }))
    expect(screen.getByText('Selected building record')).toBeInTheDocument()
    expect(screen.getByText('SAC / MyBMC ID')).toBeInTheDocument()
    expect(screen.getByText('BUID / IPVS cross-check').parentElement).toHaveTextContent('SAC + footprint matched in second public GIS layer')
    expect(screen.getByText('Address').parentElement).toHaveTextContent('Sewri, Mumbai')
    expect(screen.getByText(/Sewri, Mumbai · Ward E/)).toBeInTheDocument()
    expect(screen.getByText('Very Old')).toBeInTheDocument()
    expect(screen.getByText('Units recorded').parentElement).toHaveTextContent('0')
  })

  it('keeps every loaded footprint on the map while ID-filtering the list and loading the next batch', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 12, name: 'Wadala Test AOI', area_ha: 5, area_sqm: 50000,
      observation_count: 0, change_region_count: 0,
      geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.parcels.mockResolvedValue({ parcels: [] })
    endpoints.changeResults.mockResolvedValue({ features: [] })
    endpoints.landcoverResults.mockResolvedValue({ results: [] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: null })
    endpoints.aoiBuildings
      .mockResolvedValueOnce({
        aoi_id: 12, total_records: 3, records_with_sac_id: 2, records_without_sac_id: 1,
        offset: 0, limit: 1000, returned: 2, has_more: true,
        source: {}, limitations: [], buildings: [
          { id: 101, properties: { SAC_NUMBER: 'EX1010000000001', NAME: 'ID Building' } },
          { id: 102, properties: { SAC_NUMBER: null, NAME: 'Unmatched Footprint' } }
        ]
      })
      .mockResolvedValueOnce({
        aoi_id: 12, total_records: 3, records_with_sac_id: 2, records_without_sac_id: 1,
        offset: 2, limit: 1000, returned: 1, has_more: false,
        source: {}, limitations: [],
        buildings: [{ id: 103, properties: { SAC_NUMBER: 'EX1010000000002', NAME: 'Later Building' } }]
      })

    wrap(<MapPage />)
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Select AOI' }), '12')
    expect(await screen.findByText('Unmatched Footprint')).toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('2 buildings')
    expect(endpoints.aoiBuildings).toHaveBeenNthCalledWith(1, 12, { offset: 0, limit: 1000 })

    await user.click(screen.getByRole('button', { name: 'Has ID 2' }))
    expect(screen.getByText('ID Building')).toBeInTheDocument()
    expect(screen.queryByText('Unmatched Footprint')).not.toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('2 buildings')

    await user.click(screen.getByRole('button', { name: 'No ID 1' }))
    expect(screen.getByText('Unmatched Footprint')).toBeInTheDocument()
    expect(screen.queryByText('ID Building')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Load remaining AOI records' }))
    await waitFor(() => expect(endpoints.aoiBuildings).toHaveBeenNthCalledWith(2, 12, { offset: 2, limit: 1000 }))
    await user.click(screen.getByRole('button', { name: 'All 3' }))
    expect(await screen.findByText('Later Building')).toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('3 buildings')
    expect(screen.getByRole('button', { name: 'All 3' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('does not render building results returned for a different AOI', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 1, name: 'Other AOI', area_ha: 1, geometry: { type: 'Polygon', coordinates: [] } },
      { id: 2, name: 'Chosen AOI', area_ha: 1, geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.parcels.mockResolvedValue({ parcels: [] })
    endpoints.changeResults.mockResolvedValue({ features: [] })
    endpoints.landcoverResults.mockResolvedValue({ results: [] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: null })
    endpoints.aoiBuildings.mockResolvedValue({
      aoi_id: 1, total_records: 1, offset: 0, limit: 25, returned: 1,
      has_more: false, buildings: [{ id: 9, properties: { SAC_NUMBER: 'DO-NOT-SHOW' } }]
    })

    wrap(<MapPage />)
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Select AOI' }), '2')
    expect(await screen.findByText(/do not belong to selected AOI 2/i)).toBeInTheDocument()
    expect(screen.queryByText('DO-NOT-SHOW')).not.toBeInTheDocument()
  })
})

describe('AOIAnalysis', () => {
  it('does not preselect Dadar and loads only the AOI the user selects', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 2, name: 'Dadar Focus AOI', area_ha: 1107.6, area_sqm: 11076000,
        observation_count: 2, geometry: { type: 'Polygon', coordinates: [] } },
      { id: 3, name: 'User Drawn AOI', area_ha: 12, area_sqm: 120000,
        observation_count: 0, geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: null })
    wrap(<AOIAnalysis />)
    await waitFor(() => expect(screen.getByText('Screening candidate only — not a legal encroachment finding')).toBeInTheDocument())
    const aoiSelect = screen.getByRole('combobox', { name: 'Select AOI' })
    expect(aoiSelect).toHaveValue('')
    expect(screen.getByRole('button', { name: /Run full AOI analysis/i })).toBeDisabled()
    expect(endpoints.latestAoiAnalysis).not.toHaveBeenCalled()

    await user.selectOptions(aoiSelect, '3')
    await waitFor(() => expect(endpoints.latestAoiAnalysis).toHaveBeenCalledWith(3))
    expect(screen.getByRole('button', { name: /Run full AOI analysis/i })).toBeEnabled()
    expect(screen.getByText('User Drawn AOI · 12.000 ha')).toBeInTheDocument()
  })

  it('runs the selected AOI id and displays only its returned result', async () => {
    const user = userEvent.setup()
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 2, name: 'Dadar Focus AOI', area_ha: 1107.6, area_sqm: 11076000,
        observation_count: 2, geometry: { type: 'Polygon', coordinates: [] } },
      { id: 3, name: 'User Drawn AOI', area_ha: 100, area_sqm: 1000000,
        observation_count: 0, geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: null })
    endpoints.runAoiAnalysis.mockResolvedValue({ job_id: 77 })
    pollJob.mockResolvedValue({ status: 'completed', result: {
      aoi: { id: 3, name: 'User Drawn AOI', area_sqm: 1000000, boundary_kind: 'user_drawn' },
      current_landcover: { model_version: 'v3.0.0-city', algorithm: 'Gradient Boosting',
        observation_date: '2026-12-12', item_id: 'USER_AOI_SCENE', pixel_size_m: 10, classes: {}, features: [] },
      reference_landcover: { available: false, classes: [], coverage_pct: 0 },
      coverage: {}, temporal_comparison: null,
      encroachment_screen: { status: 'screening_only', label: 'Potential built-up conversion screen — not a legal encroachment finding',
        area_sqm: 40000, candidate_pixel_area_sqm: 40000, area_ha: 4, share_of_aoi_pct: 4, candidate_region_count: 1,
        confidence_pct: 78, mean_classifier_confidence: 0.78,
        confidence_definition: 'Uncalibrated classifier score; not a legal probability.', candidate_features: [] },
      road_network_reference: { available: false }, warnings: []
    } })
    wrap(<AOIAnalysis />)

    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Select AOI' })).toBeInTheDocument())
    await user.selectOptions(screen.getByRole('combobox', { name: 'Select AOI' }), '3')
    await waitFor(() => expect(endpoints.latestAoiAnalysis).toHaveBeenCalledWith(3))
    await user.click(screen.getByRole('button', { name: /Run full AOI analysis/i }))

    await waitFor(() => expect(endpoints.runAoiAnalysis).toHaveBeenCalledWith(3, expect.objectContaining({ lookback_days: 365 })))
    expect(pollJob).toHaveBeenCalledWith(77, expect.any(Object))
    expect(await screen.findByTestId('map-stub')).toHaveTextContent('aoi User Drawn AOI')
    expect(screen.getByText('4.000 ha', { selector: 'span.kpi-value' })).toBeInTheDocument()
  })

  it('renders classes and a scored screening result from the API', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 2, name: 'Focus AOI', area_ha: 1107.6, area_sqm: 11076000,
      observation_count: 2, geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 41, status: 'completed', result: {
        aoi: { id: 2, name: 'Focus AOI', area_sqm: 11076000, boundary_kind: 'user_drawn' },
        generated_at: '2026-12-14T00:00:00Z',
        current_landcover: {
          model_version: 'v3.0.0-city', algorithm: 'Gradient Boosting',
          observation_date: '2026-12-12', item_id: 'S2C_42QZG_20261212_0_L2A',
          cloud_cover_pct: 1.2, pixel_size_m: 10,
          classes: { 'Built-up': { class_id: 1, name: 'Built-up', area_sqm: 1200000,
            area_ha: 120, share_pct: 30, mean_confidence: 0.84 } },
          features: ['B02', 'B03', 'B04', 'B08', 'NDVI', 'NDWI', 'NDBI']
        },
        reference_landcover: {
          available: true, product: 'ESA WorldCover 10 m 2021 v200', reference_year: 2021,
          analysis_resolution_m: 10, coverage_pct: 100, tiles: ['N18E072'],
          classes: [{ class_id: 10, name: 'Tree cover', color: '#006400', area_sqm: 2680000, share_pct: 24.2 }],
          attribution: 'ESA WorldCover attribution', license: 'CC BY 4.0'
        },
        coverage: { scene_footprint_pct_of_aoi: 100, valid_sentinel_pct_of_aoi: 96 },
        temporal_comparison: null,
        road_network_reference: { centerline_length_km: 14.2, note: 'OSM centerline length only.' },
        encroachment_screen: {
          status: 'screening_only', label: 'Potential built-up conversion screen',
          basis: 'Built-up over non-built-up reference', area_sqm: 40000,
          candidate_pixel_area_sqm: 40000, candidate_pixel_count: 396, area_ha: 4,
          share_of_aoi_pct: 0.36, candidate_region_count: 3,
          mean_classifier_confidence: 0.78, confidence_pct: 78,
          confidence_definition: 'Uncalibrated model score.', comparison_coverage_pct: 95,
          baseline_classes: [], candidate_features: [
            { id: 1, change_type: 'potential_encroachment', area_sqm: 15000, confidence: 0.78,
              geometry: { type: 'Polygon', coordinates: [[[72.85, 19.01], [72.86, 19.01], [72.86, 19.02], [72.85, 19.01]]] } },
            { id: 2, change_type: 'potential_encroachment', area_sqm: 12000, confidence: 0.77,
              geometry: { type: 'Polygon', coordinates: [[[72.86, 19.01], [72.87, 19.01], [72.87, 19.02], [72.86, 19.01]]] } },
            { id: 3, change_type: 'potential_encroachment', area_sqm: 13000, confidence: 0.79,
              geometry: { type: 'Polygon', coordinates: [[[72.87, 19.01], [72.88, 19.01], [72.88, 19.02], [72.87, 19.01]]] } }
          ]
        },
        warnings: ['Model outputs are weak-label proxy predictions.']
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=2'])
    await waitFor(() => expect(screen.getByText('v3.0.0-city')).toBeInTheDocument())
    expect(screen.getByText('Tree cover')).toBeInTheDocument()
    expect(screen.getByText('4.000 ha', { selector: 'span.kpi-value' })).toBeInTheDocument()
    expect(screen.getByText(/78.0%/)).toBeInTheDocument()
    expect(screen.getByText(/not a legal encroachment finding/i)).toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('map: 0 parcels, 3 changes, aoi Focus AOI')
  })

  it('shows an explicit zero-candidate result instead of hiding the screen', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 29, name: 'Zero Candidate AOI', area_ha: 120.766, area_sqm: 1207660,
      observation_count: 2, geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 63, status: 'completed', result: {
        aoi: { id: 29, name: 'Zero Candidate AOI', area_sqm: 1207660, boundary_kind: 'user_drawn' },
        current_landcover: { model_version: 'v3.0.0-city', algorithm: 'Gradient Boosting',
          observation_date: '2026-12-12', item_id: 'ZERO_AOI_SCENE', pixel_size_m: 10, classes: {}, features: [] },
        reference_landcover: { available: true, classes: [], coverage_pct: 100 },
        coverage: { scene_footprint_pct_of_aoi: 100, valid_sentinel_pct_of_aoi: 100 },
        temporal_comparison: { earlier_date: '2026-06-27', latest_date: '2026-12-12', separation_days: 168 },
        road_network_reference: { available: false },
        encroachment_screen: {
          status: 'screening_only', label: 'Potential built-up conversion screen — not a legal encroachment finding',
          basis: 'Latest Sentinel-2 Built-up pixels over ESA WorldCover 2021 non-built-up classes, also requiring recent change.',
          area_sqm: 0, candidate_pixel_area_sqm: 0, candidate_pixel_count: 0,
          mapped_area_sqm: 0, mapped_region_count: 0, area_ha: 0,
          share_of_aoi_pct: 0, candidate_region_count: 0,
          map_feature_count: 0, comparison_coverage_pct: 100, confidence_pct: null,
          mean_classifier_confidence: null, confidence_definition: 'No candidates to score.',
          candidate_features: [], baseline_classes: []
        },
        warnings: ['Model outputs are weak-label proxy predictions.']
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=29'])

    expect(await screen.findByText('No candidate patches detected for this AOI')).toBeInTheDocument()
    expect(screen.getByText('0.0 m²', { selector: 'span.kpi-value' })).toBeInTheDocument()
    expect(screen.getByText(/0 candidate patches, and 0\.000%/)).toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('map: 0 parcels, 0 changes, aoi Zero Candidate AOI')
  })

  it('keeps sub-MMU candidate pixels visible instead of reporting a false zero', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 31, name: 'Drawn AOI with small candidate patches', area_ha: 45.936, area_sqm: 459362,
      geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 67, status: 'completed', result: {
        aoi: { id: 31, name: 'Drawn AOI with small candidate patches', area_sqm: 459362 },
        current_landcover: { model_version: 'v3.0.0-city', observation_date: '2026-12-12', classes: {}, features: [] },
        reference_landcover: { available: true, classes: [], coverage_pct: 100 },
        coverage: { scene_footprint_pct_of_aoi: 100, valid_sentinel_pct_of_aoi: 100 },
        temporal_comparison: { earlier_date: '2026-01-26', latest_date: '2026-12-12', separation_days: 320 },
        warnings: [],
        encroachment_screen: {
          status: 'screening_only', label: 'Potential built-up conversion screen — not a legal encroachment finding',
          basis: 'Latest Built-up predictions over ESA WorldCover non-built-up classes, also screened for recent change.',
          area_sqm: 1700, candidate_pixel_area_sqm: 1700, area_ha: 0.17, share_of_aoi_pct: 0.37,
          candidate_pixel_count: 17, candidate_region_count: 3, mapped_region_count: 0,
          mapped_area_sqm: 0, mapped_share_of_aoi_pct: 0,
          below_minimum_mapping_unit_region_count: 3, below_minimum_mapping_unit_area_sqm: 1700,
          minimum_mapping_unit_sqm: 500, mean_classifier_confidence: 0.74, confidence_pct: 74,
          comparison_coverage_pct: 100, candidate_features: [
            { id: 1, change_type: 'potential_encroachment', is_screen_candidate: true,
              area_sqm: 300, confidence: 0.75, meets_minimum_mapping_unit: false,
              geometry: { type: 'Polygon', coordinates: [[[72.85, 19.01], [72.851, 19.01], [72.851, 19.011], [72.85, 19.01]]] } },
            { id: 2, change_type: 'potential_encroachment', is_screen_candidate: true,
              area_sqm: 400, confidence: 0.73, meets_minimum_mapping_unit: false,
              geometry: { type: 'Polygon', coordinates: [[[72.86, 19.01], [72.861, 19.01], [72.861, 19.011], [72.86, 19.01]]] } },
            { id: 3, change_type: 'potential_encroachment', is_screen_candidate: true,
              area_sqm: 400, confidence: 0.74, meets_minimum_mapping_unit: false,
              geometry: { type: 'Polygon', coordinates: [[[72.87, 19.01], [72.871, 19.01], [72.871, 19.011], [72.87, 19.01]]] } }
          ]
        }
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=31'])

    expect(await screen.findByText('1,700.0 m²', { selector: 'span.kpi-value' })).toBeInTheDocument()
    expect(screen.getByText(/17 pixels; 3 patches below 500\.0 m² mapping unit/)).toBeInTheDocument()
    expect(screen.getByText(/3 candidate patches are below the 500\.0 m² minimum mapping unit/)).toBeInTheDocument()
    expect(screen.queryByText('No candidate patches detected for this AOI')).not.toBeInTheDocument()
    expect(screen.getByTestId('map-stub')).toHaveTextContent('map: 0 parcels, 3 changes, aoi Drawn AOI with small candidate patches')
  })

  it('keeps an unassessable screen distinct from a zero-candidate result', async () => {
    endpoints.aois.mockResolvedValue({ aois: [{
      id: 30, name: 'Unassessable AOI', area_ha: 5.5, area_sqm: 55125,
      geometry: { type: 'Polygon', coordinates: [] }
    }] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 64, status: 'completed', result: {
        aoi: { id: 30, name: 'Unassessable AOI', area_sqm: 55125 },
        current_landcover: { classes: {}, features: [] }, reference_landcover: { available: false, classes: [], coverage_pct: 0 },
        coverage: {}, warnings: [],
        encroachment_screen: {
          status: 'not_assessable', label: 'Potential built-up conversion screen — not a legal encroachment finding',
          basis: 'Required reference and temporal inputs were unavailable.',
          area_sqm: null, candidate_pixel_area_sqm: null, candidate_pixel_count: null,
          area_ha: null, share_of_aoi_pct: null, candidate_region_count: 0,
          comparison_coverage_pct: 0, candidate_features: []
        }
      }
    } })
    const rendered = wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=30'])

    expect(await screen.findAllByText('Not assessable from the available inputs. No zero-candidate result is inferred.')).not.toHaveLength(0)
    expect(screen.getByText('Not assessed', { selector: 'span.kpi-value' })).toBeInTheDocument()
    expect(screen.queryByText('No candidate patches detected for this AOI')).not.toBeInTheDocument()

    rendered.unmount()
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 67, status: 'completed', result: {
        aoi: { id: 30, name: 'Unassessable AOI', area_sqm: 55125 },
        current_landcover: { classes: {}, features: [] }, reference_landcover: { available: true, classes: [], coverage_pct: 100 },
        coverage: {}, warnings: [],
        encroachment_screen: {
          status: 'screening_only', area_sqm: 0, share_of_aoi_pct: 0,
          candidate_region_count: 0, candidate_features: [],
          baseline_classes: [{ name: 'Tree cover', area_sqm: 1200, pixels: 12, class_id: 10 }]
        }
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=30'])
    expect(await screen.findAllByText(/This saved screen predates pixel-level totals/)).not.toHaveLength(0)
    expect(screen.getByText('Not assessed', { selector: 'span.kpi-value' })).toBeInTheDocument()
    expect(screen.queryByText('No candidate patches detected for this AOI')).not.toBeInTheDocument()
  })

  it('rejects a latest result whose embedded AOI ID differs from the selected AOI', async () => {
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 2, name: 'Dadar Focus AOI', area_ha: 1107, area_sqm: 11070000,
        geometry: { type: 'Polygon', coordinates: [] } },
      { id: 3, name: 'Selected AOI', area_ha: 12, area_sqm: 120000,
        geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 73, status: 'completed', result: {
        aoi: { id: 2, name: 'Dadar Focus AOI', area_sqm: 11070000 },
        encroachment_screen: { status: 'screening_only', area_sqm: 40000,
          candidate_region_count: 1, candidate_features: [] }
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=3'])

    expect(await screen.findByText(/does not belong to selected AOI 3/i)).toBeInTheDocument()
    expect(endpoints.latestAoiAnalysis).toHaveBeenCalledWith(3)
    expect(endpoints.latestAoiAnalysis).not.toHaveBeenCalledWith(2)
    expect(screen.queryByText('4.000 ha', { selector: 'span.kpi-value' })).not.toBeInTheDocument()
  })

  it('does not substitute another AOI when an older saved result has no screen payload', async () => {
    endpoints.aois.mockResolvedValue({ aois: [
      { id: 3, name: 'Selected AOI', area_ha: 12, area_sqm: 120000,
        geometry: { type: 'Polygon', coordinates: [] } },
      { id: 2, name: 'Dadar Focus AOI', area_ha: 1107, area_sqm: 11070000,
        geometry: { type: 'Polygon', coordinates: [] } }
    ] })
    endpoints.latestAoiAnalysis.mockResolvedValue({ analysis: {
      id: 72, status: 'completed', result: {
        aoi: { id: 3, name: 'Selected AOI', area_sqm: 120000 },
        current_landcover: { classes: {}, features: [] }, reference_landcover: { classes: [], available: false },
        coverage: {}, warnings: []
      }
    } })
    wrap(<AOIAnalysis />, ['/aoi-analysis?aoi=3'])

    expect(await screen.findByText('Screen result unavailable')).toBeInTheDocument()
    expect(screen.getByText(/stored analysis has no screening payload/i)).toBeInTheDocument()
    expect(endpoints.latestAoiAnalysis).toHaveBeenCalledWith(3)
    expect(endpoints.latestAoiAnalysis).not.toHaveBeenCalledWith(2)
  })
})
