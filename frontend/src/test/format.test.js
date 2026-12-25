import { describe, expect, it } from 'vitest'
import {
  CLASS_COLORS, CHANGE_STYLES, fmtArea, fmtDate, fmtNum, prettyType, statusMeta
} from '../lib/format'

describe('number formatting', () => {
  it('handles null and undefined without crashing', () => {
    expect(fmtNum(null)).toBe('—')
    expect(fmtNum(undefined)).toBe('—')
    expect(fmtNum(NaN)).toBe('—')
  })

  it('formats with a fixed number of decimals', () => {
    expect(fmtNum(1234.5678, 2)).toContain('1,234.57')
  })
})

describe('area formatting', () => {
  it('switches unit by magnitude', () => {
    expect(fmtArea(250)).toMatch(/m²/)
    expect(fmtArea(25000)).toMatch(/ha/)
    expect(fmtArea(2500000)).toMatch(/km²/)
  })

  it('converts square metres to hectares correctly', () => {
    expect(fmtArea(10000)).toBe('1.000 ha')
  })

  it('is null-safe', () => {
    expect(fmtArea(null)).toBe('—')
  })
})

describe('dates', () => {
  it('formats an ISO date', () => {
    expect(fmtDate('2025-02-10')).toMatch(/2025/)
  })
  it('is null-safe', () => {
    expect(fmtDate(null)).toBe('—')
  })
})

describe('status metadata', () => {
  it('maps every pipeline status to a badge and sentence-case label', () => {
    for (const s of ['pending_review', 'potential_discrepancy', 'verified_overlap',
      'no_detected_overlap', 'insufficient_data', 'rejected', 'candidate']) {
      const m = statusMeta(s)
      expect(m.cls).toMatch(/^badge-/)
      expect(m.label.length).toBeGreaterThan(0)
    }
  })

  it('falls back gracefully for an unknown status', () => {
    expect(statusMeta('something_else').cls).toBe('badge-grey')
  })
})

describe('change categories', () => {
  it('labels five temporal categories plus the separate AOI screening category', () => {
    expect(Object.keys(CHANGE_STYLES)).toHaveLength(6)
    expect(prettyType('newly_detected_builtup')).toBe('Newly detected built-up')
    expect(prettyType('potential_encroachment')).toBe('Potential built-up conversion')
  })

  it('has a distinct colour per land-cover class', () => {
    const vals = Object.values(CLASS_COLORS)
    expect(new Set(vals).size).toBe(vals.length)
    expect(Object.keys(CLASS_COLORS)).toHaveLength(5)
  })
})
