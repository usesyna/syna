import { useTranslation } from 'react-i18next'
import { AuditLog } from '@/features/audit/AuditLog'
import { INSTANCE_ACTIONS } from '@/features/audit/describe'
import type { DescribeContext } from '@/features/audit/describe'
import { AdminPage } from './AdminPage'
import { useInstanceUsers } from './api'

// Instance events name no levels or projects.
const context: DescribeContext = {
  levelName: (rank) => String(rank),
  projectName: () => undefined,
}

export function ActivityPage() {
  const { t } = useTranslation('admin')
  const users = useInstanceUsers(500)
  return (
    <AdminPage title={t('activity.title')} lead={t('activity.lead')}>
      <AuditLog
        scope={{ kind: 'instance' }}
        actions={INSTANCE_ACTIONS}
        people={(users.data ?? []).map((user) => ({ id: user.id, name: user.name }))}
        context={context}
      />
    </AdminPage>
  )
}
