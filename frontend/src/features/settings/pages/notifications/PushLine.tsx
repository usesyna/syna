import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, Check } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useInstance, useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import {
  settingsKeys,
  useDevices,
  useRemoveDevice,
  useTestDevice,
  useUpdateSettings,
} from '@/features/notifications/api'
import type { Device, Settings } from '@/features/notifications/api'
import {
  deviceKnown,
  lookHere,
  PushError,
  pushSource,
  pushState,
  turnOffPush,
  turnOnPush,
} from '@/features/notifications/push'
import { formatRelative } from '@/lib/format'
import { inApp, nativePush } from '@/lib/server'
import { useToast } from '@/lib/toast'
import { usePhone } from '@/lib/layout'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line, SwitchLine } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { Item, Items, touch } from '../pieces'

const browserKey = ['notifications', 'push', 'browser'] as const

/** On an iPhone or iPad only an app added to the Home Screen can receive notifications. */
function needsHomeScreen(): boolean {
  const { userAgent, maxTouchPoints } = navigator
  return /iPhone|iPad|iPod/.test(userAgent) || (/Macintosh/.test(userAgent) && maxTouchPoints > 1)
}

/**
 * Notifications on this device. The state is worked out on every visit from the browser and the
 * server together, never from a stored flag: the server forgets a device when its session ends.
 */
export function PushLine({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const nameOfLine = useLineName()
  const phone = usePhone()
  const queryClient = useQueryClient()
  const notify = useToast()
  const userId = useMe().data!.user.id
  const source = pushSource(useInstance().data)
  const devices = useDevices(settings.push_available)
  const removeDevice = useRemoveDevice()
  const update = useUpdateSettings()
  const { save, saving } = useSaveLine('you.push')
  const [asking, setAsking] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const browser = useQuery({
    queryKey: browserKey,
    queryFn: () => lookHere(userId),
    staleTime: 0,
    // Back from the settings of the phone.
    refetchOnWindowFocus: inApp,
  })

  const mine = browser.data?.deviceId ?? null
  const others = (devices.data ?? []).filter((device) => device.id !== mine)
  const name = inApp
    ? t('lines.you.pushDevice')
    : phone
      ? t('lines.you.pushPhone')
      : nameOfLine('you.push')
  const words = inApp ? 'youNotifications.push.app' : 'youNotifications.push'
  const labelOf = (device: Device) => device.label || tOld('settings.push.unnamed')
  const state = pushState({
    browserCanPush: browser.data?.browserCanPush ?? false,
    serverCanPush: settings.push_available && Boolean(source),
    permission: browser.data?.permission ?? 'default',
    browserSubscribed: browser.data?.browserSubscribed ?? false,
    serverKnows: deviceKnown(devices.data, mine) && settings.push_enabled,
  })
  const look = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: browserKey }),
      queryClient.invalidateQueries({ queryKey: settingsKeys.devices }),
    ])

  async function turnOn() {
    if (!source) return
    setAsking(true)
    setFailure(null)
    // Asking the browser comes first: a permission not given is an answer, not a failed save.
    try {
      await turnOnPush(source, userId)
    } catch (error) {
      setFailure(
        error instanceof PushError
          ? inApp && error.reason === 'failed'
            ? t('youNotifications.push.app.failed')
            : tOld(`settings.push.failure.${error.reason}`)
          : errorMessage(error),
      )
      void look()
      return
    } finally {
      setAsking(false)
    }
    void save(
      async () => {
        try {
          await update.mutateAsync({ push_enabled: true })
        } finally {
          await look()
        }
      },
      { keepOpen: true },
    )
  }

  function turnOff() {
    setFailure(null)
    void save(
      async () => {
        try {
          if (mine) await removeDevice.mutateAsync(mine)
          await turnOffPush(userId)
          if (!others.length) await update.mutateAsync({ push_enabled: false })
        } finally {
          await look()
        }
      },
      { keepOpen: true },
    )
  }

  if (settings.push_available && devices.isError)
    return (
      <Line
        id="you.push"
        name={name}
        value=""
        why={<span role="alert">{errorMessage(devices.error)}</span>}
        end={
          <Button size="sm" className={touch} onClick={() => void devices.refetch()}>
            {t('page.retry')}
          </Button>
        }
      />
    )
  if (browser.isPending || (settings.push_available && devices.isPending))
    return <Line id="you.push" name={name} />

  const onOthers = settings.push_enabled ? joinNames(others.map(labelOf), i18n.language) : ''
  const list = others.length ? (
    <div className="grid gap-1">
      <h3 className="text-sm font-semibold">{t('youNotifications.push.others')}</h3>
      <Items label={t('youNotifications.push.others')}>
        {others.map((device) => (
          <Item
            key={device.id}
            title={labelOf(device)}
            sub={
              <>
                {device.service}
                {device.last_used_at
                  ? `${device.service ? ', ' : ''}${tOld('settings.push.lastUsed', {
                      when: formatRelative(device.last_used_at, i18n.language),
                    })}`
                  : null}
              </>
            }
            end={
              <>
                <TestButton
                  id={device.id}
                  name={t('youNotifications.push.testOn', { device: labelOf(device) })}
                />
                <Button
                  size="sm"
                  variant="ghost"
                  className={touch}
                  aria-label={t('youNotifications.push.removeNamed', { device: labelOf(device) })}
                  loading={removeDevice.isPending && removeDevice.variables === device.id}
                  onClick={() =>
                    removeDevice.mutate(device.id, {
                      onSuccess: () =>
                        notify({
                          title: t('youNotifications.push.removed', { device: labelOf(device) }),
                        }),
                      onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
                    })
                  }
                >
                  {t('youNotifications.push.remove')}
                </Button>
              </>
            }
          />
        ))}
      </Items>
    </div>
  ) : null

  if (state !== 'on' && state !== 'off') {
    const home = !inApp && state === 'unsupported' && needsHomeScreen()
    return (
      <Line
        id="you.push"
        name={name}
        value={
          home
            ? t('youNotifications.push.homeScreen')
            : state === 'unavailable'
              ? t('youNotifications.push.unavailable')
              : t(`${words}.${state}`)
        }
        why={
          state === 'blocked' ? (
            <span role={failure ? 'alert' : undefined}>
              {inApp
                ? t('youNotifications.push.app.blockedHelp')
                : tOld('settings.push.body.blocked')}
            </span>
          ) : undefined
        }
        end={
          inApp && state === 'blocked' ? (
            <Button size="sm" className={touch} onClick={() => void nativePush().openSettings()}>
              {t('youNotifications.push.app.openSettings')}
            </Button>
          ) : undefined
        }
      >
        {list}
      </Line>
    )
  }

  const on = state === 'on'
  return (
    <SwitchLine
      id="you.push"
      name={name}
      checked={on}
      disabled={asking || saving}
      onCheckedChange={(next) => (next ? void turnOn() : turnOff())}
      value={
        on
          ? onOthers
            ? t('youNotifications.push.hereAndOn', { devices: onOthers })
            : t('youNotifications.push.here')
          : onOthers
            ? t('youNotifications.push.onlyOn', { devices: onOthers })
            : t('youNotifications.push.no')
      }
      why={
        failure ? (
          <span role="alert" className="text-danger-text">
            {failure}
          </span>
        ) : undefined
      }
    >
      <div className="grid gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {on && mine ? <TestButton id={mine} /> : null}
          <Help>{t(`${words}.${on ? 'onHelp' : 'offHelp'}`)}</Help>
        </div>
        {list}
      </div>
    </SwitchLine>
  )
}

/** Sends a test to one device; what went wrong comes from the push service. */
function TestButton({ id, name }: { id: string; name?: string }) {
  const { t } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const notify = useToast()
  const test = useTestDevice()
  const sent = Boolean(test.data?.delivered)
  const failed = (description?: string) =>
    notify({ tone: 'error', title: tOld('settings.push.testFailed'), description })
  return (
    <>
      <Button
        size={name ? 'sm' : 'md'}
        variant={name ? 'ghost' : 'secondary'}
        className={touch}
        aria-label={name}
        loading={test.isPending}
        onClick={() =>
          test.mutate(id, {
            onSuccess: (result) => (result.delivered ? undefined : failed(result.detail)),
            onError: (error) => failed(errorMessage(error)),
          })
        }
      >
        {name ? null : sent ? <Check aria-hidden /> : <Bell aria-hidden />}
        {t(sent ? 'youNotifications.push.tested' : 'youNotifications.push.test')}
      </Button>
      <span role="status" className="sr-only">
        {sent ? t('youNotifications.push.tested') : ''}
      </span>
    </>
  )
}
