import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { EmptyState } from '@/components/ui/EmptyState'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useLinkedPages, useLinkedWorkspace } from './api'
import { useServer } from './context'
import { LinkedTrouble } from './LinkedTrouble'
import { Nodes } from './Nodes'
import { linkedPaths } from './paths'

/** The pages and databases of a project. */
export function LinkedProject() {
  const { t } = useTranslation('linked')
  const server = useServer()
  const { workspaceId = '', projectId = '' } = useParams()
  const pages = useLinkedPages(server.id, projectId)
  const projects = useLinkedWorkspace(server.id, workspaceId).data?.projects
  const name = projects?.find((item) => item.id === projectId)?.name ?? ''
  usePageTitle({ label: server.name, href: linkedPaths.home(server.id) }, name)
  if (pages.isError)
    return (
      <LinkedTrouble server={server} error={pages.error} onRetry={() => void pages.refetch()} />
    )
  return (
    <>
      <h1 className="mb-3 min-h-8 font-display text-2xl font-bold tracking-display text-balance">
        {name}
      </h1>
      {!pages.data ? (
        <ListLoading rows={6} />
      ) : pages.data.length ? (
        <Nodes server={server} nodes={pages.data} />
      ) : (
        <EmptyState title={t('empty.title')} description={t('empty.body', { name: server.name })} />
      )}
    </>
  )
}
