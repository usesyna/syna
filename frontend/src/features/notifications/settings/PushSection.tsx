import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useInstance, useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { settingsKeys, useDevices, useRemoveDevice, useTestDevice } from '../api'
import type { Device, Settings } from '../api'
import {
  PushError,
  browserCanPush,
  browserSubscription,
  deviceKnown,
  permission,
  pushState,
  rememberedDevice,
  turnOffPush,
  turnOnPush,
} from '../push'
import { useSave } from './useChange'

/**
 * Push on this device. The state is worked out on every visit from the browser
 * and the server together, never from a stored flag: the server forgets a device
 * when its session ends, and the person must be told rather than left waiting.
 */
export function PushSection({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('notifications')
  const queryClient = useQueryClient()
  const notify = useToast()
  const userId = useMe().data!.user.id
  const instance = useInstance()
  const devices = useDevices(settings.push_available)
  const removeDevice = useRemoveDevice()
  const testDevice = useTestDevice()
  const { save } = useSave()
  const [asking, setAsking] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [permissionNow, setPermissionNow] = useState(permission())

  const browser = useQuery({
    queryKey: ['notifications', 'push', 'browser'],
    queryFn: async () => Boolean(await browserSubscription()),
    staleTime: 0,
  })

  const publicKey = instance.data?.push_public_key ?? null
  const mine = rememberedDevice(userId)
  const state = pushState({
    browserCanPush: browserCanPush(),
    serverCanPush: settings.push_available && Boolean(publicKey),
    permission: permissionNow,
    browserSubscribed: browser.data ?? false,
    serverKnows: deviceKnown(devices.data, userId) && settings.push_enabled,
  })
  const others = (devices.data ?? []).filter((device) => device.id !== mine)

  async function turnOn() {
    if (!publicKey) return
    setAsking(true)
    setFailure(null)
    try {
      await turnOnPush(publicKey, userId)
      save({ push_enabled: true })
    } catch (error) {
      setFailure(
        error instanceof PushError
          ? t(`settings.push.failure.${error.reason}`)
          : errorMessage(error),
      )
    } finally {
      setPermissionNow(permission())
      setAsking(false)
      void queryClient.invalidateQueries({ queryKey: ['notifications', 'push'] })
      void queryClient.invalidateQueries({ queryKey: settingsKeys.devices })
    }
  }

  async function turnOff() {
    try {
      if (mine) await removeDevice.mutateAsync(mine)
      await turnOffPush(userId)
      if (others.length === 0) save({ push_enabled: false })
    } catch (error) {
      notify({
        tone: 'error',
        title: t('settings.push.offFailed'),
        description: errorMessage(error),
      })
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['notifications', 'push'] })
    }
  }

  function test(device: Device) {
    testDevice.mutate(device.id, {
      onSuccess: (result) =>
        notify({
          tone: result.delivered ? 'success' : 'error',
          title: result.delivered ? t('settings.push.testSent') : t('settings.push.testFailed'),
          description: result.delivered ? undefined : result.detail,
        }),
      onError: (error) =>
        notify({
          tone: 'error',
          title: t('settings.push.testFailed'),
          description: errorMessage(error),
        }),
    })
  }

  const loading = browser.isPending || (settings.push_available && devices.isPending)

  return (
    <div className="grid max-w-[34rem] gap-5">
      <div className="grid gap-2">
        {loading ? (
          <p className="text-sm text-fg-subtle">{t('settings.push.checking')}</p>
        ) : (
          <>
            <h3 className="text-sm font-semibold">{t(`settings.push.state.${state}`)}</h3>
            <p className="max-w-[60ch] text-sm text-fg-muted">{t(`settings.push.body.${state}`)}</p>
            {failure ? (
              <p role="alert" className="text-sm text-danger-text">
                {failure}
              </p>
            ) : null}
            {state === 'off' ? (
              <div>
                <Button variant="primary" loading={asking} onClick={() => void turnOn()}>
                  {t('settings.push.turnOn')}
                </Button>
              </div>
            ) : null}
            {state === 'on' ? (
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={() => {
                    const device = devices.data?.find((item) => item.id === mine)
                    if (device) test(device)
                  }}
                >
                  {t('settings.push.test')}
                </Button>
                <Button variant="ghost" onClick={() => void turnOff()}>
                  {t('settings.push.turnOff')}
                </Button>
              </div>
            ) : null}
          </>
        )}
      </div>

      {others.length > 0 ? (
        <div className="grid gap-2">
          <h3 className="text-sm font-semibold">{t('settings.push.others')}</h3>
          <ul className="divide-y divide-border border-y border-border">
            {others.map((device) => (
              <li key={device.id} className="flex items-center gap-3 py-2">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">
                    {device.label || t('settings.push.unnamed')}
                  </span>
                  <span className="block truncate text-xs text-fg-subtle">
                    {device.service}
                    {device.last_used_at
                      ? ` · ${t('settings.push.lastUsed', { when: formatRelative(device.last_used_at, i18n.language) })}`
                      : ''}
                  </span>
                </span>
                <Button size="sm" variant="ghost" onClick={() => test(device)}>
                  {t('settings.push.test')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  loading={removeDevice.isPending && removeDevice.variables === device.id}
                  onClick={() => removeDevice.mutate(device.id)}
                >
                  {t('settings.push.remove')}
                </Button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
