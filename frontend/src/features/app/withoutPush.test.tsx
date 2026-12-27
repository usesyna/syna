import { screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

// The app as it is when it was built without the native side of notifications.
beforeEach(async () => {
  vi.resetModules()
  vi.stubGlobal('synaApp', { server: null })
  vi.stubGlobal('Capacitor', { Plugins: {} })
  await i18n.changeLanguage('en')
})
afterEach(() => vi.unstubAllGlobals())

const instance = { capabilities: [], push_public_key: 'key', push_relay_url: null }
const settings = {
  push_available: true,
  push_enabled: true,
  keywords: [],
  time_zone: 'Europe/Rome',
}

it('works without the native side of notifications', async () => {
  const { inApp, nativePush } = await import('@/lib/server')
  expect(inApp).toBe(true)
  await nativePush().unread({ count: 3 })
  await nativePush().turnOff()
  nativePush()
    .addListener('open', () => {})
    .remove()
  expect((await nativePush().state()).supported).toBe(false)

  const { showPage } = await import('@/features/settings/pages/testPage')
  const { AppPush } = await import('./AppPush')
  const { PushOffer } = await import('./PushOffer')
  const { default: Settings } = await import('@/features/settings/pages/NotificationsPage')
  showPage(
    () => (
      <>
        <AppPush />
        <PushOffer />
        <Settings />
      </>
    ),
    {
      'GET instance': instance,
      'GET notifications/settings': settings,
      'GET notifications/counts': { total: 3, workspaces: [] },
      'GET notifications/push/subscriptions': [],
    },
  )
  await waitFor(() => expect(screen.getByText('Not available yet')).toBeInTheDocument())
  expect(screen.queryByRole('button', { name: 'Turn on notifications' })).toBeNull()
})
