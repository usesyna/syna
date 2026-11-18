import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Monitor } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useSignOut } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { twoStepKeys } from './twoStep'

type Session = Schemas['SessionOut']

/** Where this account is signed in, with a way to end each one. */
export function SessionsSection() {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const signOut = useSignOut()
  const sessions = useQuery({
    queryKey: twoStepKeys.sessions,
    queryFn: () => unwrap(api.GET('/api/v1/auth/sessions')),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: twoStepKeys.sessions })

  const end = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/auth/sessions/{session_id}', { params: { path: { session_id: id } } }),
      ),
    onSuccess: async () => {
      await refresh()
      notify({ title: t('sessions.ended') })
    },
  })
  const endOthers = useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/auth/sessions')),
    onSuccess: async () => {
      await refresh()
      notify({ title: t('sessions.othersEnded') })
    },
  })

  if (sessions.isPending) return <ListLoading rows={2} />
  if (sessions.isError) {
    return <LoadError error={sessions.error} onRetry={sessions.refetch} className="p-0 sm:p-0" />
  }
  const others = sessions.data.filter((session) => !session.current)
  const failure = end.error ?? endOthers.error

  return (
    <div className="grid gap-4">
      {failure ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}
      <ul className="border-y border-border">
        {[...sessions.data]
          .sort((a, b) => Number(b.current) - Number(a.current))
          .map((session) => (
            <SessionRow
              key={session.id}
              session={session}
              pending={end.isPending && end.variables === session.id}
              onEnd={() =>
                session.current ? signOut.mutate(paths.login()) : end.mutate(session.id)
              }
            />
          ))}
      </ul>
      {others.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button loading={endOthers.isPending} onClick={() => endOthers.mutate()}>
            {t('sessions.endOthers')}
          </Button>
          <p className="text-sm text-fg-subtle">{t('sessions.endOthersHelp')}</p>
        </div>
      ) : (
        <p className="text-sm text-fg-subtle">{t('sessions.onlyThis')}</p>
      )}
    </div>
  )
}

function SessionRow({
  session,
  pending,
  onEnd,
}: {
  session: Session
  pending: boolean
  onEnd: () => void
}) {
  const { t, i18n } = useTranslation('account')
  return (
    <li className="flex items-center gap-3 border-b border-border py-3 last:border-b-0">
      <Monitor aria-hidden className="shrink-0 text-fg-subtle" />
      <div className="grid min-w-0 flex-1 gap-0.5 text-sm">
        <p className="flex flex-wrap items-center gap-2 font-medium text-fg">
          {t('sessions.signedIn', { when: formatRelative(session.created_at, i18n.language) })}
          {session.current ? <Badge tone="info">{t('sessions.current')}</Badge> : null}
          {session.method === 'passkey' ? <Badge>{t('sessions.passkey')}</Badge> : null}
        </p>
        <p className="text-fg-subtle">
          {t('sessions.detail', {
            started: formatDateTime(session.created_at, i18n.language),
            expires: formatDateTime(session.expires_at, i18n.language),
          })}
        </p>
      </div>
      <Button
        size="sm"
        loading={pending}
        aria-label={
          session.current
            ? t('sessions.signOutThis')
            : t('sessions.signOutLabel', {
                when: formatDateTime(session.created_at, i18n.language),
              })
        }
        onClick={onEnd}
      >
        {t('sessions.signOut')}
      </Button>
    </li>
  )
}
