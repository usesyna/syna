import { screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ActivityPage from './ActivityPage'
import { showPage } from './testPage'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('starts from what the address asks for', async () => {
  showPage(
    ActivityPage,
    { 'GET workspaces/w1/audit': { items: [], next_cursor: null } },
    '/settings/w/acme/activity?action=mcp.write',
  )
  expect(await screen.findByText('Nothing like that happened.')).toBeVisible()
  expect(screen.getByLabelText('What happened')).toHaveDisplayValue('Things done by an assistant')
  const asked = vi.mocked(fetch).mock.calls.map(([request]) => new URL((request as Request).url))
  const audit = asked.filter((url) => url.pathname.endsWith('/audit'))
  expect(audit.map((url) => url.searchParams.get('action'))).toEqual(['mcp.write'])
})
