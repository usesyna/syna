import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ProjectActivity } from './ProjectActivity'

function showActivity() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProjectActivity projectId="handbook-id" projectSlug="handbook" workspaceSlug="studio" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(async () => {
  cleanup()
  vi.unstubAllGlobals()
  await i18n.changeLanguage('en')
})

it('shows localized counts and fetches the matching items when each count opens', async () => {
  await i18n.changeLanguage('it')
  const timestamp = new Date().toISOString()
  const request = vi.fn(async (input: Request) => {
    const path = new URL(input.url).pathname
    const base = '/api/v1/projects/handbook-id/activity'
    if (path === base) return Response.json({ pages_updated: 1, facts_verified: 2 })
    if (path === `${base}/pages`)
      return Response.json({
        items: [{ id: 'guide', title: 'Guida', excerpt: null, activity_at: timestamp }],
        next_offset: null,
      })
    if (path === `${base}/facts`)
      return Response.json({
        items: [
          { id: 'receipt', title: null, excerpt: 'Conserva le ricevute.', activity_at: timestamp },
          { id: 'limit', title: 'Limite di spesa', excerpt: null, activity_at: timestamp },
        ],
        next_offset: null,
      })
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', request)
  showActivity()

  const pages = await screen.findByRole('button', { name: '1 pagina aggiornata' })
  const facts = screen.getByRole('button', { name: '2 fatti verificati' })
  expect(screen.getByText('Ultimi 7 giorni')).toBeVisible()
  expect(request).toHaveBeenCalledTimes(1)

  fireEvent.click(pages)
  const updated = within(screen.getByRole('dialog', { name: 'Pagine aggiornate' }))
  expect(await updated.findByRole('link', { name: /Guida/ })).toHaveAttribute(
    'href',
    '/w/studio/p/handbook/pages/guide',
  )
  fireEvent.keyDown(updated.getByRole('heading'), { key: 'Escape' })

  fireEvent.click(facts)
  const verified = within(screen.getByRole('dialog', { name: 'Fatti verificati' }))
  expect(await verified.findByRole('link', { name: /Conserva le ricevute/ })).toHaveAttribute(
    'href',
    '/w/studio/memories/receipt',
  )
  expect(verified.getAllByRole('link')).toHaveLength(2)
})

it('shows an empty week without showing any count controls', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ pages_updated: 0, facts_verified: 0 }))
  showActivity()

  expect(await screen.findByText('No recent changes')).toBeVisible()
  expect(screen.getByText('Last 7 days')).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
})
