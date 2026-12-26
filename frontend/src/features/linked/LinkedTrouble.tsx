import { ArrowUpRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { settingsPaths } from '@/lib/paths'
import { troubleOf } from './api'
import type { LinkedServer, Trouble } from './api'
import { there } from './paths'

/** Leaves this server for the other one, in a tab of its own. */
export function OpenThere({
  server,
  href = there(server),
  primary,
}: {
  server: LinkedServer
  href?: string
  primary?: boolean
}) {
  const { t } = useTranslation('linked')
  return (
    <Button asChild variant={primary ? 'primary' : 'secondary'} size={primary ? 'md' : 'sm'}>
      <a href={href} target="_blank" rel="noopener noreferrer">
        {t('openThere', { host: server.host })}
        <ArrowUpRight aria-hidden />
      </a>
    </Button>
  )
}

const LINK_AGAIN: Trouble[] = ['ended']
const TRY_AGAIN: Trouble[] = ['unreachable', 'slow', 'invalid', 'too_many', 'here']

/** One linked server has a problem: said about that server, with what can be done. */
export function LinkedTrouble({
  server,
  error,
  onRetry,
}: {
  server: LinkedServer
  error: unknown
  onRetry?: () => void
}) {
  return (
    <TroubleNote
      server={server}
      trouble={troubleOf(error)}
      detail={troubleOf(error) === 'here' ? errorMessage(error) : undefined}
      onRetry={onRetry}
    />
  )
}

export function TroubleNote({
  server,
  trouble,
  detail,
  onRetry,
}: {
  server: LinkedServer
  trouble: Trouble
  detail?: string
  onRetry?: () => void
}) {
  const { t } = useTranslation('linked')
  return (
    <div role="alert" className="py-4">
      <EmptyState
        titleAs="h2"
        title={t(`trouble.${trouble}.title`, { name: server.name })}
        description={detail ?? t(`trouble.${trouble}.body`, { name: server.name })}
        actions={
          <>
            {onRetry && TRY_AGAIN.includes(trouble) ? (
              <Button variant="primary" onClick={onRetry}>
                {t('retry')}
              </Button>
            ) : null}
            {LINK_AGAIN.includes(trouble) ? (
              <Button asChild variant="primary">
                <Link to={settingsPaths.you('servers', `server:${server.id}`)}>
                  {t('linkAgain')}
                </Link>
              </Button>
            ) : null}
            <Button asChild>
              <a href={there(server)} target="_blank" rel="noopener noreferrer">
                {t('openThere', { host: server.host })}
                <ArrowUpRight aria-hidden />
              </a>
            </Button>
          </>
        }
      />
    </div>
  )
}
