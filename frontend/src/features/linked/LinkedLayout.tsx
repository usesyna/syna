import { useTranslation } from 'react-i18next'
import { Link, NavLink, Outlet, useMatch, useParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { navTabClasses } from '@/components/ui/Tabs'
import { useWorkspaceCrumb } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { offers, useForgetWhenOver, useLinkedCounts, useLinkedServers, useLinkingOn } from './api'
import type { LinkedServer } from './api'
import { OpenThere, TroubleNote } from './LinkedTrouble'
import { linkedPaths } from './paths'

/**
 * Everything of a linked server is under this head: its name, its address and the way to it
 * stay in sight, whatever is open.
 */
export function LinkedLayout() {
  const { t } = useTranslation('linked')
  const { serverId } = useParams()
  const on = useLinkingOn()
  const servers = useLinkedServers()
  useWorkspaceCrumb(false)
  if (servers.isError)
    return <LoadError error={servers.error} onRetry={() => void servers.refetch()} />
  if (on && !servers.data) return <ListLoading rows={6} />
  const server = servers.data?.find((item) => item.id === serverId)
  if (!server)
    return (
      <Page title={t('missing.title')}>
        <EmptyState
          title={t('missing.lead')}
          description={t('missing.body')}
          actions={
            <Button asChild variant="primary">
              <Link to={settingsPaths.you('servers')}>{t('missing.action')}</Link>
            </Button>
          }
        />
      </Page>
    )
  return <ServerArea key={server.id} server={server} />
}

function ServerArea({ server }: { server: LinkedServer }) {
  const { t } = useTranslation('linked')
  useForgetWhenOver(server)
  const count = useLinkedCounts([server])[server.id] ?? 0
  // A page and a database have a way of their own to where they are on that server.
  const page = useMatch('/servers/:serverId/pages/:id')
  const database = useMatch('/servers/:serverId/databases/:id')
  const precise = page ?? database ?? server.state !== 'linked'
  const tabs = [
    { to: linkedPaths.home(server.id), label: t('tabs.browse'), end: true, shown: true },
    {
      to: linkedPaths.search(server.id),
      label: t('tabs.search'),
      shown: offers(server, 'search'),
    },
    {
      to: linkedPaths.notifications(server.id),
      label: t('tabs.notifications'),
      count,
      shown: offers(server, 'notifications'),
    },
  ].filter((tab) => tab.shown)
  return (
    <div className="mx-auto w-full max-w-260 px-5 pt-5 pb-16 sm:px-10">
      <header>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
          <Link
            to={linkedPaths.home(server.id)}
            className="flex min-w-0 flex-1 basis-56 items-center gap-3 rounded-sm"
          >
            <Avatar name={server.name} icon={server.icon} size="lg" shape="square" decorative />
            <span className="grid min-w-0">
              <span className="truncate font-display text-lg leading-tight font-semibold tracking-heading">
                {server.name}
              </span>
              <span className="truncate text-sm text-fg-muted">
                {t('asAccount', { host: server.host, email: server.account_email })}
              </span>
            </span>
          </Link>
          {precise ? null : <OpenThere server={server} />}
        </div>
        {server.state === 'linked' ? (
          <nav
            aria-label={server.name}
            className="mt-3 flex gap-5 overflow-x-auto border-b border-border"
          >
            {tabs.map((tab) => (
              <NavLink key={tab.to} to={tab.to} end={tab.end} className={navTabClasses}>
                {tab.label}
                {tab.count ? (
                  <Count
                    value={tab.count}
                    tone="accent"
                    role="img"
                    aria-label={t('unread', { count: tab.count })}
                  />
                ) : null}
              </NavLink>
            ))}
          </nav>
        ) : null}
      </header>
      <div className="mt-6">
        {server.state === 'linked' ? (
          <Outlet context={server} />
        ) : (
          <TroubleNote
            server={server}
            trouble={server.state === 'ended' ? 'ended' : 'host_not_allowed'}
          />
        )}
      </div>
    </div>
  )
}
