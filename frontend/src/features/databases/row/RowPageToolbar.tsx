import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate } from 'react-router'
import { isApiError } from '@/api/client'
import type { Project, Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { pagePaths } from '@/features/pages/paths'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import { fetchRow, useDatabase, useRow } from '../api'
import { rememberRowVisit, rowPosition, useRowKeys } from './navigation'
import type { RowOrigin } from './navigation'
import { RowNavigation } from './RowNavigation'

async function readableNeighbor(databaseId: string, ids: string[]) {
  for (const id of ids) {
    try {
      const row = await fetchRow(id)
      if (row.database_id === databaseId && !row.trashed_at) return id
    } catch (error) {
      if (!isApiError(error, 404) && !isApiError(error, 403)) throw error
    }
  }
}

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
  const index = source?.rowIds.indexOf(rowId) ?? -1
  const neighbors = useQuery({
    queryKey: ['databases', databaseId, 'row-neighbors', rowId, location.key],
    enabled: Boolean(databaseId && source && index >= 0),
    retry: false,
    queryFn: async () => {
      const [previous, next] = await Promise.all([
        readableNeighbor(databaseId!, source!.rowIds.slice(0, index).reverse()),
        readableNeighbor(databaseId!, source!.rowIds.slice(index + 1)),
      ])
      return { previous, next }
    },
  })
  const position = { ...rowPosition([], rowId), ...neighbors.data }
  const step = useCallback(
    (direction: -1 | 1) => {
      const next = direction < 0 ? position.previous : position.next
      if (!source || !next) return
      rememberRowVisit(source, next)
      void navigate(pagePaths.page(workspace.slug, project.slug, next), {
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
