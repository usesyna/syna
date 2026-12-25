import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ChatPage from './ChatPage'
import { showPage } from './testPage'

const settings = {
  calls: 'off',
  link_previews: true,
  integration_link_previews: false,
  custom_emoji: 'everyone',
  notification_text: 'full',
  notification_text_limit: 'full',
  models: {},
}

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(start: object = {}) {
  let now: object = { ...settings, ...start }
  return showPage(ChatPage, {
    'GET workspaces/w1/settings': () => now,
    'PATCH workspaces/w1/settings': (body: unknown) => (now = { ...now, ...(body as object) }),
  })
}

it('flips the link previews and takes it back', async () => {
  const { sent } = show()
  const previews = await screen.findByRole('switch', { name: 'Link previews' })
  await waitFor(() => expect(previews).toBeChecked())
  await userEvent.click(previews)
  await waitFor(() => expect(previews).not.toBeChecked())
  await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))
  await waitFor(() => expect(previews).toBeChecked())
  expect(sent.map(({ body }) => body)).toEqual([{ link_previews: false }, { link_previews: true }])
})

it('brings the default down with the most that may be shown outside', async () => {
  const { sent } = show()
  await userEvent.click(await screen.findByRole('button', { name: /^Email and phone can show/ }))
  await userEvent.click(
    (await screen.findAllByRole('radio')).find((radio) => !radio.matches('[data-state=checked]'))!,
  )
  await waitFor(() =>
    expect(sent[0]?.body).toEqual({
      notification_text_limit: 'summary',
      notification_text: 'summary',
    }),
  )
})

it('turns rooms on with their address, and forgets them when it is closed', async () => {
  const user = userEvent.setup()
  const { sent } = show()
  const rooms = async () => {
    await user.click(await screen.findByRole('button', { name: /^When someone calls/ }))
    await user.click(
      (await screen.findAllByRole('radio')).find(
        (radio) => radio.getAttribute('value') === 'rooms',
      )!,
    )
    return screen.findByText(/Rooms need an address/)
  }
  await rooms()
  await user.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByText(/Rooms need an address/)).toBeNull())
  await user.click(await screen.findByRole('button', { name: /^Address of the rooms/ }))
  expect(screen.queryByText(/Rooms need an address/)).toBeNull()
  await user.click(await screen.findByRole('button', { name: 'Use the public Jitsi server' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).not.toHaveProperty('calls')
})
