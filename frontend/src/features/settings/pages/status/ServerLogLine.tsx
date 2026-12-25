import { useTranslation } from 'react-i18next'
import { useInstanceUsers } from '@/features/admin/api'
import { AuditLog } from '@/features/audit/AuditLog'
import { INSTANCE_ACTIONS } from '@/features/audit/describe'
import type { LogContext } from '@/features/audit/describe'
import { Line } from '../../lines/Line'

// What happens on the server names no levels or projects.
const context: LogContext = {
  levelName: (rank) => String(rank),
  projectName: () => undefined,
}

export function ServerLogLine() {
  const { t } = useTranslation('settings')
  return (
    <Line id="server.log" full value={t('serverStatus.log.value')}>
      <Log />
    </Line>
  )
}

function Log() {
  const users = useInstanceUsers(500)
  return (
    <AuditLog
      scope={{ kind: 'instance' }}
      actions={INSTANCE_ACTIONS}
      people={(users.data ?? []).map(({ id, name }) => ({ id, name }))}
      context={context}
    />
  )
}
