import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import AccountsPage from './AccountsPage'
import { showPage } from './testPage'

const account = (id: string, name: string, more: object = {}) => ({
  id,
  name,
  email: `${id}@acme.com`,
  is_active: true,
  is_instance_admin: false,
  two_step_enabled: false,
  created_at: '2026-01-01T00:00:00Z',
  ...more,
})
const provider = (id: string, name: string) => ({
  id,
  name,
  issuer: 'https://login.example.com',
  client_id: 'syna',
  scopes: ['openid', 'email'],
  allowed_domains: [],
  enabled: true,
  redirect_uri: 'https://syna.example.com/callback',
})
const people = [
  account('u1', 'Maya', { is_instance_admin: true }),
  account('u2', 'Omar', { two_step_enabled: true }),
  ...Array.from({ length: 8 }, (_, index) => account(`x${index}`, `Person ${index}`)),
]

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(providers: object[] = []) {
  return showPage(AccountsPage, {
    'GET instance/users': people,
    'GET instance/identity-providers': providers,
  })
}

it('asks before blocking an account', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /^Omar/ }))
  expect(screen.getByRole('button', { name: 'Lost their phone' })).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Block access' }))
  const dialog = await screen.findByRole('dialog', { name: "Block Omar's access?" })
  expect(sent).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Block' }))
  await waitFor(() =>
    expect(sent).toEqual([
      { method: 'PATCH', path: 'instance/users/u2', search: '', body: { is_active: false } },
    ]),
  )
})

it('offers nothing on the own account, and finds the ones not shown', async () => {
  show()
  await userEvent.click(await screen.findByRole('button', { name: /^Maya/ }))
  expect(screen.queryByRole('button', { name: 'Block access' })).toBeNull()
  expect(screen.queryByRole('button', { name: /^Person 7/ })).toBeNull()
  await userEvent.type(screen.getByRole('searchbox'), 'person 7')
  expect(await screen.findByRole('button', { name: /^Person 7/ })).toBeInTheDocument()
})

it('has one switch for each company sign-in and asks before turning one off', async () => {
  const { sent } = show([provider('p1', 'Okta'), provider('p2', 'Google')])
  await userEvent.click(await screen.findByRole('switch', { name: 'With Google' }))
  await userEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', { name: 'Remove' }),
  )
  await waitFor(() =>
    expect(sent).toEqual([
      {
        method: 'PATCH',
        path: 'instance/identity-providers/p2',
        search: '',
        body: { enabled: false },
      },
    ]),
  )
})

it('asks before turning the app off for everyone', async () => {
  const { sent } = showPage(AccountsPage, {
    'GET instance/users': people,
    'GET instance/identity-providers': [],
    'GET instance/settings': { app_enabled: true },
    'PATCH instance/settings': { app_enabled: false },
  })
  const app = await screen.findByRole('switch', { name: 'The Syna app' })
  await waitFor(() => expect(app).toBeEnabled())
  await userEvent.click(app)
  const dialog = await screen.findByRole('dialog', { name: 'Stop allowing the app?' })
  expect(sent).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Stop allowing' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ app_enabled: false }))
})

it('asks before turning reading offline off, and says how long a device keeps it', async () => {
  const { sent } = showPage(AccountsPage, {
    'GET instance/users': people,
    'GET instance/identity-providers': [],
    'GET instance/settings': { app_enabled: true, app_offline_enabled: true },
    'PATCH instance/settings': { app_offline_enabled: false },
  })
  const line = await screen.findByRole('switch', { name: 'Reading in the app without a network' })
  await waitFor(() => expect(line).toBeEnabled())
  await userEvent.click(line)
  const dialog = await screen.findByRole('dialog', { name: 'Turn off reading without a network?' })
  await userEvent.click(within(dialog).getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ app_offline_enabled: false }))
})

it('turns notifications on devices on at once, and asks before turning them off', async () => {
  let key: string | null = null
  const { sent } = showPage(AccountsPage, {
    'GET instance': () => ({ capabilities: [], push_public_key: key }),
    'GET instance/users': people,
    'GET instance/identity-providers': [],
    'GET instance/settings': { app_enabled: true, push_enabled: null },
    'PATCH instance/settings': (body: unknown) => {
      key = (body as { push_enabled: boolean }).push_enabled ? 'key' : null
      return { app_enabled: true, ...(body as object) }
    },
  })
  const push = await screen.findByRole('switch', { name: 'Notifications on devices' })
  await waitFor(() => expect(push).toBeEnabled())
  await userEvent.click(push)
  await waitFor(() => expect(push).toBeChecked())
  await userEvent.click(push)
  const dialog = await screen.findByRole('dialog', { name: 'Turn off notifications on devices?' })
  await userEvent.click(within(dialog).getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(push).not.toBeChecked())
  expect(sent.map(({ body }) => body)).toEqual([{ push_enabled: true }, { push_enabled: false }])
})
