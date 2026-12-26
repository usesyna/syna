import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Monitor } from 'lucide-react'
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

/** The browsers the account is signed in to. The server keeps no name for them. */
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
    onSuccess: async () => {
      await refresh()
      notify({ title: t('youSecurity.sessions.ended') })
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
    <LineList id="you.sessions" value={t('youSecurity.sessions.count', { count: list.length })}>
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
  return (
    <Thing
      id={`session:${session.id}`}
      icon={<Monitor aria-hidden className="size-4 text-fg-subtle" />}
      name={t(`youSecurity.sessions.${session.current ? 'this' : 'other'}`)}
      value={
        <span className="font-normal text-fg-muted">
          {t(`youSecurity.sessions.${session.method === 'passkey' ? 'valuePasskey' : 'value'}`, {
            start,
            end: day(session.expires_at),
          })}
        </span>
      }
      end={
        <span className="flex shrink-0 items-center gap-2 max-[760px]:flex-col max-[760px]:items-end">
          {session.current ? <Badge tone="success">{t('youSecurity.sessions.here')}</Badge> : null}
          <Button
            size="sm"
            className={touch}
            loading={pending}
            aria-label={
              session.current
                ? t('youSecurity.sessions.endThis')
                : t('youSecurity.sessions.endOther', {
                    when: formatDateTime(session.created_at, i18n.language),
                  })
            }
            onClick={onEnd}
          >
            {t('youSecurity.sessions.end')}
          </Button>
        </span>
      }
    />
  )
}
