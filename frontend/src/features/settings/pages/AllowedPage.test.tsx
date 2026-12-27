import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import AllowedPage from './AllowedPage'
import { showPage, workspace } from './testPage'

const settings = {
  create_projects: 'admins',
  public_links: 'editors',
  export: 'everyone',
  guests: 'admins',
  personal_sources: 'editors',
  connect_apps: 'everyone',
  create_agents: 'admins',
  allowed_groups: {},
  kept: {},
}
const answers = {
  'GET instance': { capabilities: ['public_links'] },
  'GET workspaces/w1/settings': settings,
  'GET workspaces/w1/rules': settings,
  'GET workspaces/w1/groups': [
    { id: 'g1', name: 'Sales', people: [], projects: [], allows: [] },
    { id: 'g2', name: 'Design', people: [], projects: [], allows: [] },
  ],
  'PATCH workspaces/w1/settings': (body: unknown) => ({ ...settings, ...(body as object) }),
  'POST workspaces/w1/settings/preview': [],
}
const line = (name: RegExp) => screen.findByRole('button', { name })

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  workspace.role = 'owner'
  vi.unstubAllGlobals()
})

it('saves at once what stops nothing', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AllowedPage, answers)
  await user.click(await line(/^Create projects/))
  await user.click(await screen.findByRole('radio', { name: 'Who can write' }))
  await waitFor(() =>
    expect(sent.map((one) => one.path)).toEqual([
      'workspaces/w1/settings/preview',
      'workspaces/w1/settings',
    ]),
  )
  expect(sent[1]?.body).toEqual({ create_projects: 'editors' })
  expect(await line(/^Create projects/)).toHaveTextContent('Who can write')
})

it('says what is there already, and leaves it only when asked', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AllowedPage, {
    ...answers,
    'POST workspaces/w1/settings/preview': [{ action: 'public_links', people: 2, things: 3 }],
  })
  await user.click(await line(/^Publish on the web/))
  await user.click(await screen.findByRole('radio', { name: 'Nobody' }))
  const question = await screen.findByRole('dialog')
  expect(question).toHaveTextContent('There are 3 things on the web')
  expect(within(question).getByRole('radio', { name: /^Turn off/ })).toBeChecked()
  expect(sent.filter((one) => one.method === 'PATCH')).toEqual([])
  await user.click(within(question).getByRole('radio', { name: /^Leave it/ }))
  await user.click(within(question).getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent.find((one) => one.method === 'PATCH')).toMatchObject({
      body: { public_links: 'off' },
      search: '?existing=keep',
    }),
  )
})

it('disconnects the apps without another choice', async () => {
  const user = userEvent.setup()
  const { sent } = showPage(AllowedPage, {
    ...answers,
    'POST workspaces/w1/settings/preview': [{ action: 'connect_apps', people: 1, things: 1 }],
  })
  await user.click(await line(/^Connect AI apps/))
  await user.click(await screen.findByRole('radio', { name: 'Who manages the workspace' }))
  const question = await screen.findByRole('dialog')
  expect(question).toHaveTextContent('The apps of one person stop')
  expect(within(question).queryByRole('radio')).toBeNull()
  await user.click(within(question).getByRole('button', { name: 'Disconnect' }))
  await waitFor(() =>
    expect(sent.find((one) => one.method === 'PATCH')).toMatchObject({
      body: { connect_apps: 'admins' },
      search: '?existing=stop',
    }),
  )
})

it('saves the groups only when they are chosen, and says nothing of other lines', async () => {
  const user = userEvent.setup()
  const chosen = { ...settings, allowed_groups: { export: ['g2'] } }
  const { sent } = showPage(AllowedPage, { ...answers, 'GET workspaces/w1/settings': chosen })
  await user.click(await line(/^Create agents/))
  await user.click(await screen.findByRole('radio', { name: /^Only these groups/ }))
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  expect(sent).toEqual([])
  await user.click(await screen.findByRole('checkbox', { name: 'Sales' }))
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent.find((one) => one.method === 'PATCH')?.body).toEqual({
      create_agents: 'groups',
      allowed_groups: { create_agents: ['g1'] },
    }),
  )
  expect(await line(/^Create agents/)).toHaveTextContent('Only Sales')
})

it('is only to read for who does not manage the workspace', async () => {
  workspace.role = 'editor'
  showPage(AllowedPage, answers)
  expect(await screen.findByText('Create projects')).toBeInTheDocument()
  expect((await screen.findAllByText('Who manages the workspace')).length).toBeGreaterThan(0)
  expect(screen.queryByRole('button', { name: /^Create projects/ })).toBeNull()
})
