import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useUsage } from '../../api'
import { Line } from '../../lines/Line'
import { fillDays } from '../../models'
import { useAccessTo } from '../pieces'
import { Costs, mergeRows, useCostValue } from './Costs'
import type { CostCut, Period } from './Costs'
import { usedFor } from './usedFor'

export function CostLine() {
  return useAccessTo('ws.cost') === 'hidden' ? null : <Cost />
}

function Cost() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const [period, setPeriod] = useState<Period>('30')
  const usage = useUsage(workspace.id, Number(period))
  const valueOf = useCostValue()
  const report = usage.data

  const cuts: CostCut[] = []
  if (report) {
    cuts.push({
      id: 'what',
      label: t('wsAi.cost.byWhat'),
      rows: mergeRows(
        report.by_feature.map((row) => {
          const what = usedFor(row.feature)
          return { key: what, name: t(`wsAi.cost.what.${what}`), totals: row }
        }),
      ),
    })
    // Alone in a workspace there is nobody to compare.
    if (workspace.kind !== 'personal')
      cuts.push({
        id: 'person',
        label: t('wsAi.cost.byPerson'),
        others: (count) => t('wsAi.cost.morePeople', { count }),
        rows: report.by_member.map((row) => ({
          key: row.user_id ?? 'automatic',
          name: row.name ?? t(row.user_id ? 'wsAi.cost.deleted' : 'wsAi.cost.automatic'),
          totals: row,
        })),
      })
  }

  return (
    <Line
      id="ws.cost"
      value={report ? valueOf(report.total, period) : usage.isError ? '' : undefined}
    >
      <Costs
        period={period}
        onPeriod={setPeriod}
        error={usage.error}
        onRetry={() => void usage.refetch()}
        report={
          report && { total: report.total, days: fillDays(report.by_day, report.since), cuts }
        }
      />
    </Line>
  )
}
