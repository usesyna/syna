import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { Toaster } from '@/lib/toast'
import type { PageOut } from '../api'
import { PageVerification } from './PageVerification'

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const page = {
  id: 'digest',
  verification: {
    can_verify: true,
    expires_at: null,
    interval_days: 0,
    owner_id: null,
    owner_name: null,
    reset_on_edit: true,
    state: 'unverified',
    verified_at: null,
    verified_by_id: null,
    verified_by_name: null,
  },
} as unknown as PageOut

it('verifies the page as a summary as it was shown, and says when that changed', async () => {
  const sent: unknown[] = []
  let shown = false
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/v1/pages/digest/summary') {
      shown = true
      return Response.json({
        item_id: 'mirror',
        needs_redo: true,
        possibly_stale: false,
        derived_from: [],
        redo_note: null,
        redo_requested_by_agent: false,
        redo_requested_at: '2026-12-07T10:00:00Z',
        revision: 'shown',
      })
    }
    expect(url.pathname).toBe('/api/v1/pages/digest/verification')
    sent.push(await request.json())
    return Response.json(
      { detail: 'The summary changed since it was shown: read it again', code: 'conflict' },
      { status: 409 },
    )
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Toaster>
        <PageVerification page={page} userId="me" canEdit closed={false}>
          <div />
        </PageVerification>
      </Toaster>
    </QueryClientProvider>,
  )
  const user = userEvent.setup()
  await waitFor(() => expect(shown).toBe(true))
  await user.click(screen.getByRole('button', { name: 'Unverified' }))
  await user.click(await screen.findByRole('button', { name: 'Verify page' }))
  await waitFor(() => expect(sent).toEqual([{ summary_revision: 'shown' }]))
  expect(
    await screen.findByText('It changed while you were looking at it: check it again.'),
  ).toBeVisible()
})
