import { useTranslation } from 'react-i18next'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { useInstanceConnections } from '@/features/sources/api'
import { ConnectInstanceSource, InstanceSourceList } from '@/features/sources/InstanceSources'
import { AdminPage } from './AdminPage'

/**
 * The sources of the whole instance, in one place: how each is doing, where what its rules
 * do not take falls back, and what waits to be sorted; and the way to connect a new one.
 */
export function InstanceSourcesPage() {
  const { t } = useTranslation('settings')
  const { t: tSources } = useTranslation('sources')
  const connections = useInstanceConnections(true)
  const empty = connections.isSuccess && connections.data.length === 0
  return (
    <AdminPage
      title={t('shell.server.sources')}
      lead={t('shell.lead.server.sources')}
      actions={empty ? null : <ConnectInstanceSource />}
    >
      {connections.isPending ? (
        <ListLoading rows={3} />
      ) : connections.isError ? (
        <LoadError error={connections.error} onRetry={() => void connections.refetch()} />
      ) : empty ? (
        <EmptyState
          titleAs="h2"
          title={tSources('instance.emptyTitle')}
          description={tSources('instance.emptyBody')}
          actions={<ConnectInstanceSource variant="primary" />}
        />
      ) : (
        <InstanceSourceList connections={connections.data} />
      )}
    </AdminPage>
  )
}
