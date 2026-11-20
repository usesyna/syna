import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import type { PageRevision } from '../api'
import { VersionRow } from './VersionsPanel'

function revision(changes: Partial<PageRevision>): PageRevision {
  return {
    id: 'r1',
    kind: 'manual',
    label: null,
    agent: null,
    title: 'Plan',
    created_at: '2026-11-17T11:56:00Z',
    created_by_id: 'u1',
    created_by_name: 'Giulia',
    restored_from_id: null,
    ...changes,
  }
}

function row(changes: Partial<PageRevision>) {
  render(<VersionRow revision={revision(changes)} onPreview={() => undefined} />)
}

describe('who a version is attributed to', () => {
  it('names the person alone when they wrote it by hand', async () => {
    await i18n.changeLanguage('en')
    row({})
    expect(screen.getByText(/Giulia/)).toBeInTheDocument()
    expect(screen.queryByText(/agent|assistant/)).not.toBeInTheDocument()
  })

  it('says an agent wrote it for the person', async () => {
    await i18n.changeLanguage('en')
    row({ agent: 'mcp' })
    expect(screen.getByText(/by Giulia via an agent/)).toBeInTheDocument()
  })

  it('says the assistant wrote it on behalf of the person', async () => {
    await i18n.changeLanguage('en')
    row({ agent: 'assistant' })
    expect(screen.getByText(/by the assistant on behalf of Giulia/)).toBeInTheDocument()
  })

  it('still says it was an agent when the person is gone', async () => {
    await i18n.changeLanguage('en')
    row({ agent: 'mcp', created_by_id: null, created_by_name: null })
    expect(screen.getByText(/via an agent/)).toBeInTheDocument()
  })

  it('is translated', async () => {
    await i18n.changeLanguage('it')
    row({ agent: 'assistant' })
    expect(screen.getByText(/dall'assistente per conto di Giulia/)).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})
