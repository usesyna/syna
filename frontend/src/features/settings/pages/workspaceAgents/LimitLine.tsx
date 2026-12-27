import { useTranslation } from 'react-i18next'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatCost } from '@/lib/format'
import { useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { SaveField } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { useChangeSettings } from '../chat/settings'
import { LineFailed, useAccessTo } from '../pieces'

const MOST = 1000

/** What the agents of each person who is not an admin may spend together in a month. */
export function LimitLine() {
  return useAccessTo('ws.agentsLimit') === 'edit' ? <ToChange /> : null
}

function ToChange() {
  const { t, i18n } = useTranslation('workspaceAgents')
  const label = useLineName()('ws.agentsLimit')
  const settings = useWorkspaceSettings(useCurrentWorkspace().id)
  const { save, saving } = useSaveLine('ws.agentsLimit')
  const change = useChangeSettings()
  if (settings.isError) return <LineFailed id="ws.agentsLimit" query={settings} />
  const now = settings.data?.agents_monthly_usd
  return (
    <Line
      id="ws.agentsLimit"
      value={
        now === undefined
          ? undefined
          : now
            ? t('limit.value', { amount: formatCost(now, i18n.language) })
            : t('limit.none')
      }
    >
      {now === undefined ? null : (
        <SaveField
          label={label}
          value={String(now)}
          inputMode="numeric"
          autoComplete="off"
          suffix={t('budget.unit')}
          help={t('limit.help')}
          validate={(text) =>
            /^\d+$/.test(text) && Number(text) <= MOST ? null : t('limit.invalid')
          }
          saving={saving}
          onSave={(text) =>
            void save(() => change({ agents_monthly_usd: Number(text) }), {
              undo: () => change({ agents_monthly_usd: now }),
            })
          }
        />
      )}
    </Line>
  )
}
