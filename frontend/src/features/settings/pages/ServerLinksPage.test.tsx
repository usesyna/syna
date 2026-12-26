import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServerLinksPage from './ServerLinksPage'
import { showPage } from './testPage'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(changes: object = {}) {
  let settings = { linking: 'off', linking_hosts: [], accept_links: false, ...changes }
  return showPage(ServerLinksPage, {
    'GET instance/settings': () => settings,
    'PATCH instance/settings': (body: unknown) => (settings = { ...settings, ...(body as object) }),
  })
}

it('starts with both switches off', async () => {
  show()
  expect(await screen.findByRole('button', { name: /No one/ })).toBeInTheDocument()
  expect(screen.getByRole('switch', { name: 'Links from other servers' })).not.toBeChecked()
})

it('saves a list only once it has names of servers', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /No one/ }))
  await userEvent.click(screen.getByRole('radio', { name: /only to the servers I list/ }))
  expect(sent).toEqual([])
  const list = screen.getByRole('textbox', { name: 'Servers, one address per line' })
  await userEvent.type(list, '*.example.org')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(screen.getByText(/“\*\.example\.org” is not an address/)).toBeInTheDocument()
  await userEvent.clear(list)
  await userEvent.type(list, 'https://syna.example.org/')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() =>
    expect(sent[0]?.body).toEqual({ linking: 'hosts', linking_hosts: ['syna.example.org'] }),
  )
})

it('asks before it ends the links there are', async () => {
  const { sent } = show({ linking: 'everyone', accept_links: true })
  await userEvent.click(await screen.findByRole('switch', { name: 'Links from other servers' }))
  const accepting = await screen.findByRole('dialog', { name: 'Stop accepting links?' })
  expect(sent).toEqual([])
  await userEvent.click(within(accepting).getByRole('button', { name: 'Stop' }))
  await waitFor(() => expect(sent[0]?.body).toEqual({ accept_links: false }))

  await userEvent.click(screen.getByRole('button', { name: /Everyone, to any server/ }))
  await userEvent.click(screen.getByRole('radio', { name: /No one/ }))
  const linking = await screen.findByRole('dialog', { name: 'Turn off other servers?' })
  await userEvent.click(within(linking).getByRole('button', { name: 'Turn off' }))
  await waitFor(() => expect(sent[1]?.body).toEqual({ linking: 'off' }))
})
