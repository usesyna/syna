import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstanceUsage } from '@/features/admin/api'
import { Line } from '../../lines/Line'
import { Costs, mergeRows, useCostValue } from '../ai/Costs'
import type { CostRow, Period } from '../ai/Costs'
import { useAccessTo } from '../pieces'

const NOTHING = { calls: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0, unpriced_calls: 0 }

export function ServerCostLine() {
  return useAccessTo('server.cost') === 'hidden' ? null : <Cost />
}

function Cost() {
  const { t } = useTranslation('settings')
  const [period, setPeriod] = useState<Period>('30')
  const usage = useInstanceUsage(Number(period))
  const valueOf = useCostValue()
  const rows: CostRow[] | undefined = usage.data?.workspaces.map((row) => ({
    key: row.workspace_id ?? 'instance',
    name:
      row.workspace_name ??
      t(row.workspace_id ? 'serverStatus.cost.deleted' : 'serverStatus.cost.instance'),
    totals: row,
  }))
  const total =
    rows && (mergeRows(rows.map((row) => ({ ...row, key: 'all' })))[0]?.totals ?? NOTHING)
  return (
    <Line id="server.cost" value={total ? valueOf(total, period) : usage.isError ? '' : undefined}>
      <Costs
        period={period}
        onPeriod={setPeriod}
        error={usage.error}
        onRetry={() => void usage.refetch()}
        report={
          total && {
            total,
            cuts: [{ id: 'workspace', label: t('serverStatus.cost.byWorkspace'), rows }],
          }
        }
      />
    </Line>
  )
}
