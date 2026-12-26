import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Skeleton } from '@/components/ui/Skeleton'
import { PageIcon } from '@/features/pages/PageIcon'
import { cn } from '@/lib/cn'
import { troubleOf, useLinkedChildren } from './api'
import type { LinkedNode, LinkedServer } from './api'
import { linkedPaths } from './paths'

/** Pages of a linked server; the pages under one are asked for when it is opened. */
export function Nodes({ server, nodes }: { server: LinkedServer; nodes: LinkedNode[] }) {
  return (
    <ul className="grid gap-px">
      {nodes.map((node) => (
        <Node key={node.id} server={server} node={node} />
      ))}
    </ul>
  )
}

function Node({ server, node }: { server: LinkedServer; node: LinkedNode }) {
  const { t } = useTranslation('linked')
  const [open, setOpen] = useState(false)
  const children = useLinkedChildren(server.id, node.id, open)
  const title = node.title || t('untitled')
  return (
    <li>
      <div className="-mx-2 flex items-center gap-1 rounded-sm hover:bg-subtle">
        {node.has_children ? (
          <button
            type="button"
            aria-expanded={open}
            aria-label={t('under', { title })}
            onClick={() => setOpen(!open)}
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm text-fg-subtle hover:text-fg max-[760px]:size-11"
          >
            <ChevronRight
              aria-hidden
              className={cn(
                'size-4 transition-[rotate] duration-(--duration-fast)',
                open && 'rotate-90',
              )}
            />
          </button>
        ) : (
          <span aria-hidden className="size-8 shrink-0 max-[760px]:size-11" />
        )}
        <Link
          to={linkedPaths.node(server.id, node)}
          className="flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-sm pr-2 max-[760px]:min-h-11"
        >
          <PageIcon kind={node.kind} icon={node.icon} className="text-fg-subtle" />
          <span className="min-w-0 truncate">{title}</span>
        </Link>
      </div>
      {open ? (
        <div className="pl-6">
          {children.data ? (
            children.data.length ? (
              <Nodes server={server} nodes={children.data} />
            ) : (
              <p className="py-1.5 pl-8 text-sm text-fg-subtle">{t('nothingUnder')}</p>
            )
          ) : children.isError ? (
            <p role="alert" className="py-1.5 pl-8 text-sm text-fg-muted">
              {t(`trouble.${troubleOf(children.error)}.title`, { name: server.name })}
            </p>
          ) : (
            <Skeleton className="my-2 ml-8 w-40" />
          )}
        </div>
      ) : null}
    </li>
  )
}
