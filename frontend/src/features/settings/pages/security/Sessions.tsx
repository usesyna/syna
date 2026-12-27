import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Laptop, Monitor, Smartphone, Tablet } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useSignOut } from '@/api/session'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { twoStepKeys } from '@/features/account/twoStep'
import { formatDateTime } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { Line, LineList, Thing } from '../../lines/Line'
import { LineFailed, touch } from '../pieces'

type Session = Schemas['SessionOut']

const DEVICE_ICONS = { ios: Smartphone, android: Smartphone, ipados: Tablet, macos: Laptop }

/** Where the account is signed in: browsers, which have no name, and devices with the app. */
export function Sessions() {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const signOut = useSignOut()
  const sessions = useQuery({
    queryKey: twoStepKeys.sessions,
    queryFn: () => unwrap(api.GET('/api/v1/auth/sessions')),
  })
  const refused = (error: unknown) => notify({ tone: 'error', title: errorMessage(error) })
  const refresh = () => queryClient.invalidateQueries({ queryKey: twoStepKeys.sessions })
  const end = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/auth/sessions/{session_id}', { params: { path: { session_id: id } } }),
      ),
    onError: refused,
    onSuccess: async (_, id) => {
      const device = sessions.data?.find((item) => item.id === id)?.app
      await refresh()
      notify({ title: t(`youSecurity.sessions.${device ? 'deviceEnded' : 'ended'}`) })
    },
  })
  const endOthers = useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/auth/sessions')),
    onError: refused,
    onSuccess: async () => {
      await refresh()
      notify({ title: t('youSecurity.sessions.othersEnded') })
    },
  })
  if (sessions.isError) return <LineFailed id="you.sessions" query={sessions} />
  if (!sessions.data) return <Line id="you.sessions" name={t('youSecurity.sessions.this')} />
  const list = [...sessions.data].sort((a, b) => Number(b.current) - Number(a.current))
  return (
    <LineList
      id="you.sessions"
      value={
        !list.some((session) => session.app)
          ? t('youSecurity.sessions.count', { count: list.length })
          : list.length === 1
            ? t('youSecurity.sessions.onlyDevice')
            : t('youSecurity.sessions.withDevices', { count: list.length })
      }
    >
      {list.map((session) => (
        <SessionThing
          key={session.id}
          session={session}
          pending={
            session.current ? signOut.isPending : end.isPending && end.variables === session.id
          }
          onEnd={() =>
            session.current
              ? signOut.mutate(paths.login(), { onError: refused })
              : end.mutate(session.id)
          }
        />
      ))}
      {list.length > 1 ? (
        <Button
          size="sm"
          className={`mt-3 ${touch}`}
          loading={endOthers.isPending}
          onClick={() => endOthers.mutate()}
        >
          {t('youSecurity.sessions.endOthers')}
        </Button>
      ) : null}
    </LineList>
  )
}

function SessionThing({
  session,
  pending,
  onEnd,
}: {
  session: Session
  pending: boolean
  onEnd: () => void
}) {
  const { t, i18n } = useTranslation('settings')
  const { t: tApp } = useTranslation('app')
  const [now] = useState(() => new Date())
  // With the day of the week the date reads well after "since" in every language.
  const day = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
    }).format(new Date(value))
  const started = new Date(session.created_at)
  const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: 'short' }).format(started)
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const start =
    started.toDateString() === now.toDateString()
      ? t('youSecurity.sessions.today', { time })
      : started.toDateString() === yesterday.toDateString()
        ? t('youSecurity.sessions.yesterday', { time })
        : t('youSecurity.sessions.day', { day: day(session.created_at) })
  const device = session.app
  const Icon = device ? DEVICE_ICONS[device.platform] : Monitor
  return (
    <Thing
      id={`session:${session.id}`}
      icon={<Icon aria-hidden className="size-4 text-fg-subtle" />}
      name={
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 wrap-anywhere">
            {device?.name ?? t(`youSecurity.sessions.${session.current ? 'this' : 'other'}`)}
          </span>
          {session.current ? <Badge tone="success">{t('youSecurity.sessions.here')}</Badge> : null}
        </span>
      }
      value={
        <span className="font-normal text-fg-muted">
          {device
            ? t('youSecurity.sessions.device', {
                platform: tApp(`platform.${device.platform}`),
                when: formatDateTime(device.last_seen_at, i18n.language),
              })
            : t(`youSecurity.sessions.${session.method === 'passkey' ? 'valuePasskey' : 'value'}`, {
                start,
                end: day(session.expires_at),
              })}
        </span>
      }
      end={
        <Button
          size="sm"
          className={touch}
          loading={pending}
          aria-label={
            device
              ? t('youSecurity.sessions.endDevice', { name: device.name })
              : session.current
                ? t('youSecurity.sessions.endThis')
                : t('youSecurity.sessions.endOther', {
                    when: formatDateTime(session.created_at, i18n.language),
                  })
          }
          onClick={onEnd}
        >
          {t('youSecurity.sessions.end')}
        </Button>
      }
    />
  )
}
