export const CLASS_COLORS = {
  1: '#e05514', // Built-up
  2: '#e0a11a', // Road
  3: '#8e5bd0', // Railway
  4: '#2f9e5f', // Vegetation/Open Area
  5: '#2f7fd1'  // Water
}
export const CLASS_NAMES = {
  1: 'Built-up', 2: 'Road', 3: 'Railway', 4: 'Vegetation/Open Area', 5: 'Water'
}

export const CHANGE_STYLES = {
  newly_detected_builtup: { color: '#ff3b30', label: 'Newly detected built-up' },
  expanded_builtup:       { color: '#ff8a00', label: 'Expanded built-up' },
  persistent_builtup:     { color: '#7a8699', label: 'Persistent built-up' },
  removed_builtup:        { color: '#3aa0ff', label: 'No longer detected' },
  uncertain_change:       { color: '#b06bff', label: 'Uncertain change' },
  potential_encroachment: { color: '#f43f5e', label: 'Potential built-up conversion' }
}

export const STATUS_META = {
  no_detected_overlap:     { cls: 'badge-grey',  label: 'No detected overlap' },
  pending_review:          { cls: 'badge-blue',  label: 'Pending review' },
  potential_discrepancy:   { cls: 'badge-amber', label: 'Potential discrepancy' },
  verified_overlap:        { cls: 'badge-red',   label: 'Verified spatial overlap' },
  insufficient_data:       { cls: 'badge-grey',  label: 'Insufficient data' },
  rejected:                { cls: 'badge-green', label: 'Rejected' },
  candidate:               { cls: 'badge-blue',  label: 'Candidate' },
  not_analysed:            { cls: 'badge-grey',  label: 'Not analysed' }
}

export const fmtNum = (v, nd = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v))
    ? '—'
    : Number(v).toLocaleString(undefined, { minimumFractionDigits: nd, maximumFractionDigits: nd })

export const fmtArea = (sqm) => {
  if (sqm === null || sqm === undefined) return '—'
  const a = Number(sqm)
  if (a >= 1000000) return `${fmtNum(a / 1e6, 2)} km²`
  if (a >= 10000) return `${fmtNum(a / 10000, 3)} ha`
  return `${fmtNum(a, 1)} m²`
}

export const fmtDate = (s) => {
  if (!s) return '—'
  try {
    return new Date(s).toLocaleDateString(undefined, {
      day: '2-digit', month: 'short', year: 'numeric'
    })
  } catch { return s }
}

export const fmtDateTime = (s) => {
  if (!s) return '—'
  try {
    return new Date(s).toLocaleString(undefined, {
      day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit'
    })
  } catch { return s }
}

export const statusMeta = (s) => STATUS_META[s] || { cls: 'badge-grey', label: s || 'unknown' }

export const prettyType = (t) =>
  (CHANGE_STYLES[t]?.label || String(t || '').replace(/_/g, ' '))
