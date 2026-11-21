import { ArrowLeft } from 'lucide-react'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { pagePaths } from '@/features/pages/paths'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import { useDatabase, useRow } from '../api'
import { rememberRowVisit, useRowKeys, useRowPosition } from './navigation'
import type { RowOrigin } from './navigation'
import { RowNavigation } from './RowNavigation'

export function RowPageToolbar({
  workspace,
  project,
  rowId,
}: {
  workspace: Workspace
  project: Project
  rowId: string
}) {
  const { t } = useTranslation('databases')
  const navigate = useNavigate()
  const location = useLocation()
  const row = useRow(rowId)
  const database = useDatabase(row.isSuccess ? row.data.database_id : undefined)
  const databaseId =
    database.isSuccess && database.data.project_id === project.id ? database.data.id : undefined
  const origin = (location.state as { rowOrigin?: RowOrigin } | null)?.rowOrigin
  const source = origin?.databaseId === databaseId ? origin : undefined
  const position = useRowPosition(
    databaseId,
    source?.queries,
    rowId,
    database.data?.properties,
    location.key,
  )
  const step = useCallback(
    (direction: -1 | 1) => {
      const next = direction < 0 ? position.previous : position.next
      if (!source || !next) return
      rememberRowVisit(source, next)
      void navigate(pagePaths.page(workspace.slug, project.slug, next), {
        // Retire the old row's controls before another keyboard or pointer action.
        flushSync: true,
        replace: true,
        state: { rowOrigin: source },
      })
    },
    [navigate, position.previous, position.next, project.slug, source, workspace.slug],
  )
  useRowKeys({ active: Boolean(databaseId && source), step })

  if (!databaseId) return null
  const params = new URLSearchParams(source?.search)
  params.delete('row')
  const back = {
    pathname: pagePaths.page(workspace.slug, project.slug, databaseId),
    search: params.toString(),
  }
  return (
    <>
      <TopBarSlot slot="back">
        <Button asChild size="sm" variant="ghost" className="shrink-0 text-fg-muted">
          <Link to={back} state={{ revealRow: rowId }} replace>
            <ArrowLeft aria-hidden className="size-4" />
            <span className="sr-only lg:not-sr-only">{t('row.back')}</span>
          </Link>
        </Button>
      </TopBarSlot>
      {source ? (
        <TopBarSlot slot="presence">
          <RowNavigation position={position} onStep={step} />
        </TopBarSlot>
      ) : null}
    </>
  )
}
