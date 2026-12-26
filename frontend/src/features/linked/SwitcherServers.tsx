import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import {
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
} from '@/components/ui/DropdownMenu'
import { settingsPaths } from '@/lib/paths'
import { useLinkedCounts, useLinkedServers } from './api'
import type { LinkedServer } from './api'
import { linkedPaths } from './paths'

/** The other servers of the person, in the menu of the workspaces. Nothing without any. */
export function SwitcherServers() {
  const servers = useLinkedServers().data
  return servers?.length ? <Servers servers={servers} /> : null
}

function Servers({ servers }: { servers: LinkedServer[] }) {
  const { t } = useTranslation('linked')
  const navigate = useNavigate()
  const counts = useLinkedCounts(servers)
  return (
    <>
      <DropdownMenuSeparator />
      <DropdownMenuLabel>{t('switcher')}</DropdownMenuLabel>
      {servers.map((server) => {
        const count = counts[server.id] ?? 0
        return (
          <DropdownMenuItem
            key={server.id}
            icon={
              <Avatar name={server.name} icon={server.icon} size="xs" shape="square" decorative />
            }
            end={
              count ? (
                <Count value={count} tone="accent" role="img" aria-label={t('unread', { count })} />
              ) : null
            }
            onSelect={() =>
              void navigate(
                server.state === 'ended'
                  ? settingsPaths.you('servers', `server:${server.id}`)
                  : linkedPaths.home(server.id),
              )
            }
          >
            <span className="block truncate">{server.name}</span>
            <span className="block truncate text-xs text-fg-muted">
              {t(`state.${server.state}`, {
                // A server that kept its address as its name says whose account it is.
                host: server.name === server.host ? server.account_email : server.host,
              })}
            </span>
          </DropdownMenuItem>
        )
      })}
    </>
  )
}

/** Whether something unread waits on another server: the dot on the closed menu. */
export function useServersWaiting(): boolean {
  const counts = useLinkedCounts(useLinkedServers().data ?? [])
  return Object.values(counts).some((count) => count > 0)
}
