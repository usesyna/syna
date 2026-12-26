import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { PageIcon } from '@/features/pages/PageIcon'
import { useSectionCollapsed } from '@/features/sidebar/collapsed'
import { SectionToggle } from '@/features/sidebar/SectionToggle'
import { rowClasses } from '@/features/shell/Sidebar'
import { cn } from '@/lib/cn'
import { grantKeys, useSharedWithMe } from './api'
import { sharedPath } from './paths'

/**
 * The pages and databases people shared with this person one by one: for a guest the only
 * content there is. Not shown while there are none.
 */
export function SharedWithMe({
  workspaces,
  only,
  className,
}: {
  workspaces: Workspace[]
  /** One workspace alone, in the sidebar of that workspace. */
  only?: string
  className?: string
}) {
  const { t } = useTranslation('grants')
  const queryClient = useQueryClient()
  const { pathname } = useLocation()
  const shared = useSharedWithMe()
  const [collapsed, toggle] = useSectionCollapsed(only ?? 'all', 'shared')
  // Shared, taken back, raised or trashed: the list and what is open are read again.
  useRealtime(
    'access.changed',
    () => void queryClient.invalidateQueries({ queryKey: grantKeys.all }),
  )
  const items = (shared.data ?? []).flatMap((item) => {
    const workspace = workspaces.find((one) => one.id === item.workspace_id)
    return workspace && (!only || only === workspace.id) ? [{ item, workspace }] : []
  })
  if (!items.length) return null
  const mixed = new Set(items.map(({ workspace }) => workspace.id)).size > 1
  return (
    <section aria-labelledby="sidebar-shared" className={cn('min-w-0', className)}>
      <div className="flex h-6.5 items-center pr-1 pl-2 text-xs font-semibold text-fg-subtle">
        <h2 id="sidebar-shared" className="flex min-w-0 flex-1">
          <SectionToggle collapsed={collapsed} onToggle={toggle} controls="sidebar-section-shared">
            {t('sidebar.title')}
          </SectionToggle>
        </h2>
      </div>
      <ul id="sidebar-section-shared" hidden={collapsed} className="grid gap-px">
        {items.map(({ item, workspace }) => {
          const path = sharedPath(workspace.slug, item.id)
          return (
            <li key={item.id}>
              <Link
                to={path}
                aria-current={
                  pathname === path || pathname.startsWith(`${path}/`) ? 'page' : undefined
                }
                className={rowClasses}
              >
                <PageIcon kind={item.kind} icon={item.icon} />
                <span className="min-w-0 flex-1 truncate">{item.title || t('untitled')}</span>
                {mixed ? (
                  <span className="max-w-24 truncate text-xs font-normal text-fg-subtle">
                    {workspace.name}
                  </span>
                ) : null}
              </Link>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
