import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { Avatar } from '@/components/ui/Avatar'
import { Skeleton } from '@/components/ui/Skeleton'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { troubleOf, useLinkedWorkspace, useLinkedWorkspaces } from './api'
import type { LinkedServer } from './api'
import { useServer } from './context'
import { LinkedTrouble } from './LinkedTrouble'
import { linkedPaths } from './paths'

/** With few workspaces their projects are in sight; with many, each asks when it is opened. */
const OPEN_UP_TO = 4

/** The workspaces of the server and the projects the person reaches there. */
export function LinkedHome() {
  const { t } = useTranslation('linked')
  const server = useServer()
  const workspaces = useLinkedWorkspaces(server.id)
  usePageTitle(server.name)
  if (workspaces.isError)
    return (
      <LinkedTrouble
        server={server}
        error={workspaces.error}
        onRetry={() => void workspaces.refetch()}
      />
    )
  if (!workspaces.data) return <ListLoading rows={6} />
  return (
    <div className="grid gap-5">
      {workspaces.data.map((workspace) => (
        <WorkspaceBlock
          key={workspace.id}
          server={server}
          workspace={{
            ...workspace,
            name: workspace.kind === 'personal' ? t('personal') : workspace.name,
          }}
          startOpen={workspaces.data.length <= OPEN_UP_TO}
        />
      ))}
    </div>
  )
}

function WorkspaceBlock({
  server,
  workspace,
  startOpen,
}: {
  server: LinkedServer
  workspace: { id: string; name: string; icon: string | null }
  startOpen: boolean
}) {
  const { t } = useTranslation('linked')
  const [open, setOpen] = useState(startOpen)
  const detail = useLinkedWorkspace(server.id, open ? workspace.id : undefined)
  return (
    <section>
      <h2>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="-mx-2 flex min-h-10 w-full cursor-pointer items-center gap-2.5 rounded-sm px-2 text-left font-semibold hover:bg-subtle max-[760px]:min-h-11"
        >
          <Avatar name={workspace.name} icon={workspace.icon} shape="square" decorative />
          <span className="min-w-0 flex-1 truncate">{workspace.name}</span>
          <ChevronRight
            aria-hidden
            className={cn(
              'size-4 text-fg-subtle transition-[rotate] duration-(--duration-fast)',
              open && 'rotate-90',
            )}
          />
        </button>
      </h2>
      {open ? (
        <div className="mt-1 border-t border-border pt-1 pl-8.5">
          {detail.data ? (
            detail.data.projects.length ? (
              <ul>
                {detail.data.projects.map((project) => (
                  <li key={project.id}>
                    <Link
                      to={linkedPaths.project(server.id, workspace.id, project.id)}
                      className="-mx-2 flex min-h-9 items-center gap-2 rounded-sm px-2 hover:bg-subtle max-[760px]:min-h-11"
                    >
                      <Avatar
                        name={project.name}
                        icon={project.icon}
                        size="xs"
                        shape="square"
                        decorative
                      />
                      <span className="min-w-0 truncate">{project.name}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="py-1.5 text-sm text-fg-subtle">{t('noProjects')}</p>
            )
          ) : detail.isError ? (
            <p role="alert" className="py-1.5 text-sm text-fg-muted">
              {t(`trouble.${troubleOf(detail.error)}.title`, { name: server.name })}
            </p>
          ) : (
            <Skeleton className="my-2 w-44" />
          )}
        </div>
      ) : null}
    </section>
  )
}
