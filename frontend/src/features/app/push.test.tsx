import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { keepAppSubscribed } from '@/features/notifications/push'
import { showPage } from '@/features/settings/pages/testPage'
import NotificationSettingsPage from '@/features/settings/pages/NotificationsPage'
import i18n from '@/i18n'
import { PushOffer } from './PushOffer'

const native = vi.hoisted(() => ({
  state: vi.fn(),
  turnOn: vi.fn(),
  registered: vi.fn(),
  turnOff: vi.fn(),
  unread: vi.fn(),
  openSettings: vi.fn(),
  addListener: vi.fn(),
}))
vi.mock('@/lib/server', async (original) => ({
  ...(await original<typeof import('@/lib/server')>()),
  inApp: true,
  nativePush: () => native,
}))

const source = { key: 'server-key', relay: 'https://push.example.com' }
const instance = {
  capabilities: [],
  push_public_key: source.key,
  push_relay_url: source.relay,
}
const settings = {
  email_available: false,
  push_available: true,
  push_enabled: true,
  briefing_hidden_projects: [],
  keywords: [],
  time_zone: 'Europe/Rome',
}
const address = {
  endpoint: 'https://push.example.com/v1/abc',
  keys: { p256dh: 'p', auth: 'a' },
  label: 'iPhone',
}
const offer = () => screen.queryByRole('button', { name: 'Turn on notifications' })
const POST = 'POST notifications/push/subscriptions'
const LIST = 'GET notifications/push/subscriptions'

beforeEach(async () => {
  await i18n.changeLanguage('en')
  for (const method of Object.values(native)) method.mockReset().mockResolvedValue(undefined)
  native.state.mockResolvedValue({ supported: true, permission: 'prompt', on: false, id: null })
  native.turnOn.mockResolvedValue({ ...address, id: null })
})
afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

const answers = {
  'GET instance': instance,
  'GET notifications/settings': settings,
  'PATCH notifications/settings': settings,
  [POST]: { id: 'd1' },
}

it('asks the phone only after a yes, and gives the server the address of the relay', async () => {
  const { sent } = showPage(PushOffer, answers)
  const on = await screen.findByRole('button', { name: 'Turn on notifications' })
  expect(native.turnOn).not.toHaveBeenCalled()
  await userEvent.click(on)
  await waitFor(() => expect(offer()).toBeNull())
  expect(native.turnOn).toHaveBeenCalledWith(source)
  expect(sent.map(({ method, path, body }) => ({ method, path, body }))).toEqual([
    { method: 'POST', path: 'notifications/push/subscriptions', body: address },
    { method: 'PATCH', path: 'notifications/settings', body: { push_enabled: true } },
  ])
  expect(native.registered).toHaveBeenCalledWith({ id: 'd1' })
})

it('is not offered again after "not now", nor where the server sends nothing to the app', async () => {
  showPage(PushOffer, answers)
  await userEvent.click(await screen.findByRole('button', { name: 'Not now' }))
  expect(offer()).toBeNull()
  cleanup()
  native.state.mockClear()
  localStorage.clear()
  showPage(PushOffer, { ...answers, 'GET instance': { ...instance, push_relay_url: null } })
  await waitFor(() => expect(native.state).toHaveBeenCalled())
  expect(offer()).toBeNull()
})

it('turns this device on and off in the settings', async () => {
  let devices: object[] = []
  const { sent } = showPage(NotificationSettingsPage, {
    ...answers,
    [LIST]: () => devices,
    [POST]: () => {
      const device = { id: 'd1', label: 'iPhone', service: 'push.example.com' }
      devices = [device]
      native.state.mockResolvedValue({ supported: true, permission: 'granted', on: true, id: 'd1' })
      return device
    },
    'DELETE notifications/push/subscriptions/d1': () => {
      devices = []
      return {}
    },
  })
  const push = await screen.findByRole('switch', { name: 'On this device' })
  await userEvent.click(push)
  await waitFor(() => expect(push).toBeChecked())
  native.turnOff.mockImplementation(() => {
    native.state.mockResolvedValue({ supported: true, permission: 'granted', on: false, id: null })
    return Promise.resolve()
  })
  await userEvent.click(push)
  await waitFor(() => expect(push).not.toBeChecked())
  expect(native.turnOff).toHaveBeenCalledOnce()
  expect(sent.map(({ method }) => method)).toEqual(['POST', 'PATCH', 'DELETE', 'PATCH'])
})

it('leads to the settings of the phone when they are off there', async () => {
  native.state.mockResolvedValue({ supported: true, permission: 'denied', on: false, id: null })
  showPage(NotificationSettingsPage, { ...answers, [LIST]: [] })
  const line = await screen.findByText('No, the phone blocks them')
  expect(line).toBeInTheDocument()
  await userEvent.click(within(document.body).getByRole('button', { name: 'Open settings' }))
  expect(native.openSettings).toHaveBeenCalledOnce()
})

it('registers again a device that changed, and forgets one taken off the list', async () => {
  const { sent } = showPage(() => null, { [LIST]: [{ id: 'other' }], [POST]: { id: 'd2' } })
  // Off, or no longer allowed: nothing is asked.
  await keepAppSubscribed(source)
  native.state.mockResolvedValue({ supported: true, permission: 'denied', on: true, id: 'd1' })
  await keepAppSubscribed(source)
  expect(native.turnOn).not.toHaveBeenCalled()

  native.state.mockResolvedValue({ supported: true, permission: 'granted', on: true, id: 'd1' })
  await keepAppSubscribed(source)
  expect(sent).toHaveLength(1)
  expect(native.registered).toHaveBeenCalledWith({ id: 'd2' })
  expect(native.turnOff).not.toHaveBeenCalled()

  native.turnOn.mockResolvedValue({ ...address, id: 'd1' })
  await keepAppSubscribed(source)
  expect(sent).toHaveLength(1)
  expect(native.turnOff).toHaveBeenCalledOnce()
})

it('says that they are not available yet, and asks nothing of the phone', async () => {
  showPage(NotificationSettingsPage, {
    ...answers,
    'GET instance': { ...instance, push_relay_url: null },
    [LIST]: [],
  })
  expect(await screen.findByText('Not available yet')).toBeInTheDocument()
  expect(screen.queryByRole('switch', { name: 'On this device' })).toBeNull()
  expect(native.turnOn).not.toHaveBeenCalled()
})
