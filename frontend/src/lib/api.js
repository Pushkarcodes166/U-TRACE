import axios from 'axios'

// Relative base: the Vite dev server proxies /api to the FastAPI backend, so the
// browser never needs a hardcoded host and the app works behind any proxy.
const api = axios.create({ baseURL: '', timeout: 120000 })

// Surface a usable message instead of a bare Axios error. The backend returns
// {detail: ...} for handled failures and {detail, error} for unexpected ones.
api.interceptors.response.use(
  (r) => r,
  (err) => {
    const d = err?.response?.data
    const msg =
      (d && (d.detail || d.error)) ||
      (err.code === 'ECONNABORTED' ? 'Request timed out' : err.message) ||
      'Request failed'
    err.friendly = typeof msg === 'string' ? msg : JSON.stringify(msg)
    return Promise.reject(err)
  }
)

export const get = (url, params) => api.get(url, { params }).then((r) => r.data)
export const post = (url, body) => api.post(url, body).then((r) => r.data)

/* ---------------------------------------------------------------- polling ---
   Jobs are real background work. We poll the backend's own job record so the
   progress bar reflects server-side stage and percentage, never a fake timer. */
export async function pollJob(jobId, { onUpdate, intervalMs = 1500, timeoutMs = 900000 } = {}) {
  const started = Date.now()
  // eslint-disable-next-line no-constant-condition
  while (true) {
    const job = await get(`/api/satellite/jobs/${jobId}`)
    if (onUpdate) onUpdate(job)
    if (job.status === 'completed' || job.status === 'failed' || job.status === 'cancelled') {
      return job
    }
    if (Date.now() - started > timeoutMs) {
      throw new Error(`Job ${jobId} did not finish within ${Math.round(timeoutMs / 1000)}s`)
    }
    await new Promise((res) => setTimeout(res, intervalMs))
  }
}

export const endpoints = {
  health: () => get('/health'),
  systemStatus: () => get('/api/system/status'),
  dataSources: () => get('/api/system/data-sources'),

  aois: () => get('/api/aoi'),
  createAoi: (b) => post('/api/aoi', b),
  aoi: (id) => get(`/api/aoi/${id}`),
  latestAoiAnalysis: (id) => get(`/api/aoi/${id}/analysis/latest`),
  aoiBuildings: (id, p) => get(`/api/aoi/${id}/buildings`, p),
  runAoiAnalysis: (id, b) => post(`/api/aoi/${id}/analysis/run`, b),

  searchCatalogue: (p) => get('/api/satellite/search', p),
  acquire: (b) => post('/api/satellite/acquire', b),
  jobs: () => get('/api/satellite/jobs'),
  job: (id) => get(`/api/satellite/jobs/${id}`),
  observations: (p) => get('/api/satellite/observations', p),
  observation: (id) => get(`/api/satellite/observations/${id}`),

  classify: (b) => post('/api/landcover/classify', b),
  landcoverResults: (p) => get('/api/landcover/results', p),
  landcoverSummary: (p) => get('/api/landcover/summary', p),

  runChange: (b) => post('/api/change-detection/run', b),
  changeResults: (p) => get('/api/change-detection/results', p),
  changeDetail: (id) => get(`/api/change-detection/${id}`),

  parcels: (p) => get('/api/parcels', p),
  searchParcels: (q) => get('/api/parcels/search', { q }),
  parcel: (id) => get(`/api/parcels/${id}`),
  parcelGeometry: (id) => get(`/api/parcels/${id}/geometry`),
  parcelDiscrepancies: (id) => get(`/api/parcels/${id}/discrepancies`),
  importParcels: (b) => post('/api/parcels/import', b),
  importJobs: () => get('/api/parcels/import-jobs'),
  importJob: (id) => get(`/api/parcels/import-jobs/${id}`),
  parcelSources: () => get('/api/parcels/sources'),

  analyzeEncroachment: (b) => post('/api/encroachment/analyze-sync', b),
  encroachmentResults: (p) => get('/api/encroachment/results', p),
  encroachmentSpillovers: (p) => get('/api/encroachment/spillovers', p),
  triagePublicLand: (b) => post('/api/encroachment/triage-public', b),
  encroachmentDetail: (id) => get(`/api/encroachment/${id}`),

  evidence: (p) => get('/api/evidence', p),
  createEvidence: (b) => post('/api/evidence', b),
  verify: (b) => post('/api/verification', b),
  verificationHistory: (p) => get('/api/verification/history', p),
  reviewQueue: () => get('/api/review-queue'),
  investigations: () => get('/api/investigations'),

  dashboard: () => get('/api/dashboard/metrics'),
  landcoverMix: () => get('/api/dashboard/landcover-mix'),
  changeTrend: () => get('/api/dashboard/change-trend'),
  activity: () => get('/api/dashboard/activity'),

  models: () => get('/api/models'),
  modelPerformance: () => get('/api/models/active/performance'),

  reports: () => get('/api/reports'),
  generateReport: (b) => post('/api/reports/generate', b)
}
