import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServersPage from './ServersPage'
import { showPage } from './testPage'

const server = {
  id: 's1',
  origin: 'https://syna.example.org',
  host: 'syna.example.org',
  name: 'Community',
  icon: null,
  account_name: 'Maya',
  account_email: 'maya@example.org',
  read_only: false,
  state: 'linked',
  abilities: ['browse', 'edit_rows'],
  linked_at: '2026-12-01T10:00:00Z',
}
const on = { 'GET instance': { capabilities: ['linked_servers'] } }

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('says it is off, and tells who runs the server where to turn it on', async () => {
  showPage(ServersPage, {})
  expect(
    await screen.findByText('The admin of this server has not turned on other servers.'),
  ).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Turn it on' })).toHaveAttribute(
    'href',
    expect.stringContaining('/settings/server/links'),
  )
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
})

it('says why a server cannot be linked, next to its address', async () => {
  const { sent } = showPage(ServersPage, {
    ...on,
    'GET linked-servers': [],
    'POST linked-servers': () =>
      new Response(JSON.stringify({ code: 'linked.not_accepting', detail: '', params: {} }), {
        status: 409,
        headers: { 'content-type': 'application/json' },
      }),
  })
  await userEvent.click(await screen.findByRole('button', { name: /Work on another Syna/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Continue there' }))
  expect(screen.getByText('Write the address of the other server.')).toBeInTheDocument()
  expect(sent).toEqual([])
  await userEvent.type(screen.getByLabelText('Address of the other server'), 'syna.example.org')
  await userEvent.click(screen.getByRole('button', { name: 'Continue there' }))
  expect(await screen.findByText(/syna\.example\.org does not accept links/)).toBeInTheDocument()
})

it('removes a server after asking, and says whether the other side knows', async () => {
  const { sent } = showPage(ServersPage, {
    ...on,
    'GET linked-servers': [server],
    'DELETE linked-servers/s1': { told: false },
  })
  await userEvent.click(await screen.findByRole('button', { name: /syna\.example\.org/ }))
  await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
  const dialog = await screen.findByRole('dialog', { name: 'Remove Community?' })
  expect(sent).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
  await waitFor(() =>
    expect(sent[0]).toMatchObject({ method: 'DELETE', path: 'linked-servers/s1' }),
  )
  expect((await screen.findAllByText(/Syna will keep telling it/)).length).toBeGreaterThan(0)
})

it('says once how the link went, and clears the address', async () => {
  const { router } = showPage(
    ServersPage,
    { ...on, 'GET linked-servers': [server] },
    '/settings/you/servers?link_error=denied',
  )
  expect((await screen.findAllByText('The link was not allowed')).length).toBeGreaterThan(0)
  await waitFor(() => expect(router.state.location.search).toBe(''))
})
