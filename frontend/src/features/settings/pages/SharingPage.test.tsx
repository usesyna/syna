import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import SharingPage from './SharingPage'
import { showPage, workspace } from './testPage'

const DAY = 86_400_000
const link = {
  id: 'k1',
  page_id: 'g1',
  page_title: 'Prices',
  project_id: 'p1',
  status: 'active',
  suspended_reason: null,
  view_count: 4,
  created_at: '2026-12-01T10:00:00Z',
  created_by: { id: 'u1', name: 'Maya' },
  confirmed_by: { id: 'u1', name: 'Maya' },
  expires_at: null,
  include_subpages: false,
  last_viewed_at: null,
  level_rank: 0,
}
const project = (id: string, name: string, days: number, workspace_id = 'w1') => ({
  id,
  name,
  kind: 'project',
  icon: null,
  workspace_id,
  trashed_at: '2026-12-01T10:00:00Z',
  purge_at: new Date(Date.now() + days * DAY - 1000).toISOString(),
})
const settings = {
  public_links: 'editors',
  public_links_show_workspace: true,
  stale_page_days: 120,
}
const answers = {
  'GET instance': { capabilities: ['public_links'] },
  'GET workspaces/w1/settings': settings,
  'PATCH workspaces/w1/settings': (body: unknown) => ({ ...settings, ...(body as object) }),
  'GET workspaces/w1/public-links': [link],
  'GET trash': [project('a', 'Later', 20), project('b', 'Soon', 2), project('c', 'Else', 1, 'w2')],
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  workspace.role = 'owner'
  workspace.kind = 'company'
  vi.unstubAllGlobals()
})

it('asks before the pages on the web stop', async () => {
  workspace.kind = 'personal'
  const user = userEvent.setup()
  const { sent } = showPage(SharingPage, answers)
  await screen.findByRole('button', { name: /^Prices/ })
  await user.click(screen.getByRole('button', { name: /^Who can publish/ }))
  await user.click(await screen.findByRole('radio', { name: /^Nobody/ }))
  const question = await screen.findByRole('dialog')
  expect(question).toHaveTextContent('One page is on the web now')
  expect(sent).toEqual([])
  await user.click(within(question).getByRole('button', { name: 'Stop the links' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ public_links: 'off' }))
  // Links that stopped do not start again with the setting.
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
})

it('asks also when no page of the reader is on the web', async () => {
  workspace.kind = 'personal'
  const user = userEvent.setup()
  const { sent } = showPage(SharingPage, { ...answers, 'GET workspaces/w1/public-links': [] })
  await user.click(await screen.findByRole('button', { name: /^Who can publish/ }))
  await user.click(await screen.findByRole('radio', { name: /^Nobody/ }))
  expect(await screen.findByRole('dialog')).toHaveTextContent("even the ones you can't open")
  expect(sent).toEqual([])
})

it('says why a page is stopped, whoever published it included', async () => {
  showPage(SharingPage, {
    ...answers,
    'GET workspaces/w1/public-links': [
      { ...link, status: 'suspended', suspended_reason: 'cannot_publish', confirmed_by: null },
      { ...link, id: 'k2', page_title: null, status: 'suspended', suspended_reason: 'trashed' },
    ],
  })
  expect(await screen.findByRole('button', { name: /^Prices/ })).toHaveTextContent(
    'whoever published it is no longer here',
  )
  expect(screen.getByRole('button', { name: /^A page you can't open/ })).toHaveTextContent(
    'in the trash',
  )
})

it('brings back only the projects of this workspace, the one that expires first on top', async () => {
  const user = userEvent.setup()
  showPage(SharingPage, answers)
  const line = await screen.findByRole('button', { name: /^Trash/ })
  await waitFor(() => expect(line).toHaveTextContent('2 projects'))
  await user.click(line)
  const names = screen.getAllByRole('button', { name: /^Restore/ })
  expect(names.map((button) => button.getAttribute('aria-label'))).toEqual([
    'Restore Soon',
    'Restore Later',
  ])
})

it('checks the days before saving them', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(SharingPage, answers)
  await user.click(await screen.findByRole('button', { name: /^Advanced/ }))
  await user.click(await screen.findByRole('button', { name: /^When a page is old/ }))
  const field = await screen.findByDisplayValue('120')
  await user.clear(field)
  await user.type(field, '0')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Write a number from 1 to 3650.')).toBeVisible()
  expect(sent).toEqual([])
  await user.clear(field)
  await user.type(field, '90')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent[0]?.body).toMatchObject({ stale_page_days: 90 }))
})

it('leaves the trash to who owns the workspace', async () => {
  workspace.role = 'admin'
  showPage(SharingPage, answers)
  await screen.findByRole('button', { name: /^Prices/ })
  expect(screen.queryByRole('button', { name: /^Trash/ })).toBeNull()
})
