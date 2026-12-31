import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { pageKeys } from '../api'
import type { PageRevision } from '../api'
import { groupWrites } from '@/features/audit/groupWrites'
import { revisionWriter } from './versionLabels'
import { VersionRow, VersionsPanel } from './VersionsPanel'

function revision(changes: Partial<PageRevision>): PageRevision {
  return {
    id: 'r1',
    kind: 'manual',
    label: null,
    agent: null,
    agent_token_id: null,
    agent_client: null,
    title: 'Plan',
    created_at: '2026-11-17T11:56:00Z',
    created_by_id: 'u1',
    created_by_name: 'Giulia',
    restored_from_id: null,
    origin: null,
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

  it('names who wrote it where the page was brought in from', async () => {
    await i18n.changeLanguage('en')
    row({ created_by_id: null, created_by_name: null, origin: { author: 'Charles B' } })
    expect(screen.getByText(/Charles B, from the import/)).toBeVisible()
  })

  it('is translated', async () => {
    await i18n.changeLanguage('it')
    row({ agent: 'assistant' })
    expect(screen.getByText(/dall'assistente per conto di Giulia/)).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })

  it('says the name the server gives an agent version in the reader language', async () => {
    await i18n.changeLanguage('it')
    row({ agent: 'mcp', label: 'Written by an agent through MCP (Import agent)' })
    expect(screen.getByText('Scritta da un agente tramite MCP (Import agent)')).toBeInTheDocument()
    expect(screen.queryByText(/Written by/)).not.toBeInTheDocument()
    cleanup()
    row({ agent: 'assistant', label: 'Written by Ask Syna, as confirmed by the person' })
    expect(
      screen.getByText('Scritta da Chiedi a Syna, con la conferma della persona'),
    ).toBeInTheDocument()
    cleanup()
    row({ agent: 'mcp', label: 'Claude Code session note' })
    expect(screen.getByText('Nota di sessione di Claude Code')).toBeInTheDocument()
    cleanup()
    // Cut at 120 characters by the server: the client recorded with it gives the name.
    const long = 'A'.repeat(100)
    row({
      agent: 'mcp',
      agent_client: long,
      label: `Written by an agent through MCP (${long})`.slice(0, 120),
    })
    expect(screen.getByText(`Scritta da un agente tramite MCP (${long})`)).toBeInTheDocument()
    cleanup()
    // A name a person gave stays as it is.
    row({ agent: null, label: 'Written by Ask Syna, as confirmed by the person' })
    expect(screen.getByText('Written by Ask Syna, as confirmed by the person')).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})

it('discloses saved versions in order and keeps each preview available', async () => {
  await i18n.changeLanguage('en')
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  const label = 'Written by an agent through MCP (Import agent)'
  const versions = [
    revision({ id: 'newer', label, agent: 'mcp' }),
    revision({ id: 'older', label, agent: 'mcp', title: 'Earlier plan' }),
    revision({ id: 'manual', label: 'Approved' }),
    revision({ id: 'single', label, agent: 'mcp' }),
  ]
  client.setQueryData(pageKeys.revisions('page'), versions)
  client.setQueryData(pageKeys.revision('page', 'older'), { ...versions[1], html: '<p>Draft</p>' })
  render(
    <QueryClientProvider client={client}>
      <VersionsPanel pageId="page" canEdit={false} open onOpenChange={() => {}} />
    </QueryClientProvider>,
  )
  const toggle = screen.getByRole('button', { name: 'Import agent saved 2 versions' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.getAllByText(label)).toHaveLength(1)
  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const entries = within(toggle.closest('li')!).getAllByRole('button', {
    name: /Written by an agent/,
  })
  expect(entries).toHaveLength(2)
  fireEvent.click(entries[1]!)
  expect(await screen.findByText('Earlier plan')).toBeVisible()
  expect(screen.getByText('<p>Draft</p>')).toBeVisible()
})

it('tells the tokens of one person apart and keeps a long client name', () => {
  const name = 'An agent with a client name long enough to be cut from the label'.repeat(2)
  const versions = [
    revision({ id: 'a', agent: 'mcp', agent_token_id: 'one', agent_client: name }),
    revision({ id: 'b', agent: 'mcp', agent_token_id: 'one', agent_client: name }),
    revision({ id: 'c', agent: 'mcp', agent_token_id: 'two', agent_client: name }),
  ]
  const groups = groupWrites(versions, revisionWriter)
  expect(groups.map((group) => group.items.map((version) => version.id))).toEqual([
    ['a', 'b'],
    ['c'],
  ])
  expect(groups[0]!.writer?.name).toBe(name)
})
