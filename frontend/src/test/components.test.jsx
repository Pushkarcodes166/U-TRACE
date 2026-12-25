import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ErrorBox, Empty, JobProgress, Kpi, Loading, StatusBadge } from '../components/ui'

describe('Kpi', () => {
  it('renders label, value and sub-text', () => {
    render(<Kpi label="Parcels loaded" value={48} sub="48 demonstration" />)
    expect(screen.getByText('Parcels loaded')).toBeInTheDocument()
    expect(screen.getByText('48')).toBeInTheDocument()
    expect(screen.getByText('48 demonstration')).toBeInTheDocument()
  })

  it('is not a clickable button when no handler is given', () => {
    render(<Kpi label="A" value={1} />)
    expect(screen.getByRole('button')).toBeDisabled()
  })
})

describe('StatusBadge', () => {
  it('renders a human label, not the raw enum', () => {
    render(<StatusBadge status="potential_discrepancy" />)
    expect(screen.getByText('Potential discrepancy')).toBeInTheDocument()
  })
})

describe('ErrorBox', () => {
  it('shows the friendly server message', () => {
    render(<ErrorBox error={{ friendly: 'No candidate change regions exist yet.' }} />)
    expect(screen.getByText('Request failed')).toBeInTheDocument()
    expect(screen.getByText(/No candidate change regions/)).toBeInTheDocument()
  })

  it('offers retry only when a handler exists', () => {
    const onRetry = vi.fn()
    const { rerender } = render(<ErrorBox error={{ message: 'x' }} />)
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
    rerender(<ErrorBox error={{ message: 'x' }} onRetry={onRetry} />)
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('renders nothing when there is no error', () => {
    const { container } = render(<ErrorBox error={null} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('JobProgress', () => {
  it('reflects server-reported progress, not a timer', () => {
    render(<JobProgress job={{ status: 'running', progress_pct: 42, stage: 'classifying', job_type: 'x' }} />)
    expect(screen.getByText(/42%/)).toBeInTheDocument()
    expect(screen.getByText(/classifying/)).toBeInTheDocument()
  })

  it('surfaces the failure detail instead of a success state', () => {
    render(<JobProgress job={{
      status: 'failed', progress_pct: 100, job_type: 'x',
      error_detail: 'STAC search failed after retries'
    }} />)
    expect(screen.getByText('failed')).toBeInTheDocument()
    expect(screen.getByText(/STAC search failed/)).toBeInTheDocument()
  })
})

describe('Empty and Loading', () => {
  it('Empty shows the action it was given', () => {
    render(<Empty title="No parcels found" hint="Load demo data" action={<button>Load</button>} />)
    expect(screen.getByText('No parcels found')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Load' })).toBeInTheDocument()
  })

  it('Loading reports what it is waiting for', () => {
    render(<Loading label="Reading dashboard metrics…" />)
    expect(screen.getByText('Reading dashboard metrics…')).toBeInTheDocument()
  })
})
