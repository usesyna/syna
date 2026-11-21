import { Plus } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useCreatePage } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { databaseKeys, invalidateRows } from '../api'
import { useDatabaseContext } from '../context'
import type { Row, SubpageValue } from '../model/types'

const PREVIEW_COUNT = 2

const controlEvents = {
  onMouseDown: (event: React.MouseEvent) => event.stopPropagation(),
  onPointerDown: (event: React.PointerEvent) => event.stopPropagation(),
  onKeyDown: (event: React.KeyboardEvent) => event.stopPropagation(),
  onClick: (event: React.MouseEvent) => event.stopPropagation(),
}

export function SubpagesCell({
  row,
  value,
  editable = true,
}: {
  row: Pick<Row, 'id' | 'project_id'>
  value: unknown
  editable?: boolean
}) {
  const { t } = useTranslation('databases')
  const { database, workspace, project, canEdit } = useDatabaseContext()
  const { mutate, isPending } = useCreatePage(row.project_id)
  const navigate = useNavigate()
  const notify = useToast()
  const client = useQueryClient()
  const pages = Array.isArray(value) ? (value as SubpageValue[]) : []
  const more = pages.length - PREVIEW_COUNT
  const empty = pages.length === 0

  function createPage() {
    mutate(
      { title: '', kind: 'doc', parent_id: row.id },
      {
        onSuccess: (page) => {
          void invalidateRows(client, database.id)
          void client.invalidateQueries({ queryKey: databaseKeys.row(row.id) })
          void navigate(pagePaths.page(workspace.slug, project.slug, page.id), {
            state: { created: true },
          })
        },
        onError: (error) =>
          notify({
            title: t('subpages.createFailed'),
            description: errorMessage(error),
            tone: 'error',
          }),
      },
    )
  }

  return (
    <span className="flex w-full min-w-0 items-center gap-1">
      {pages.slice(0, PREVIEW_COUNT).map((page) => {
        const title = page.title || t('untitled')
        return (
          <Link
            key={page.id}
            to={pagePaths.page(workspace.slug, project.slug, page.id)}
            title={title}
            {...controlEvents}
            className="inline-flex h-6 max-w-24 min-w-0 items-center gap-1 rounded-xs border border-border bg-subtle px-1.5 text-xs font-medium text-fg-muted hover:border-border-strong hover:bg-surface hover:text-fg focus-visible:border-focus"
          >
            <PageIcon kind={page.kind} icon={page.icon} className="size-3 text-fg-subtle" />
            <span className="truncate">{title}</span>
          </Link>
        )
      })}
      {more > 0 ? (
        <span
          title={t('subpages.more', { count: more })}
          aria-label={t('subpages.more', { count: more })}
          className="shrink-0 px-1 text-xs text-fg-subtle tabular-nums"
        >
          +{more}
        </span>
      ) : null}
      {canEdit && editable ? (
        <button
          {...controlEvents}
          type="button"
          aria-label={t('subpages.create')}
          title={t('subpages.create')}
          disabled={isPending}
          onClick={(event) => {
            event.stopPropagation()
            createPage()
          }}
          className={cn(
            'inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded-xs px-1 text-xs text-fg-muted hover:bg-muted hover:text-fg focus-visible:opacity-100 disabled:cursor-wait disabled:text-fg-disabled',
            !empty &&
              'ml-auto pointer-fine:group-not-hover/row:not-focus-visible:opacity-0 pointer-fine:group-not-hover/card:not-focus-visible:opacity-0 pointer-fine:group-not-hover/list:not-focus-visible:opacity-0',
          )}
        >
          <Plus aria-hidden className="size-3.5" />
          {empty ? t('subpages.new') : null}
        </button>
      ) : null}
    </span>
  )
}
