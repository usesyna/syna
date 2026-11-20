import { BarChart3 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Breakdown } from '@/features/settings/UsageSection'
import { AdminPage } from './AdminPage'
import { AgentModeSection } from './AgentModeSection'
import { useInstanceUsage } from './api'

type Period = '7' | '30' | '90'

export function UsagePage() {
  const { t } = useTranslation('admin')
  const [period, setPeriod] = useState<Period>('30')
  const usage = useInstanceUsage(Number(period))

  return (
    <AdminPage
      title={t('usage.title')}
      lead={t('usage.lead')}
      actions={
        <SegmentedControl<Period>
          label={t('usage.period')}
          value={period}
          onValueChange={setPeriod}
          options={(['7', '30', '90'] as const).map((value) => ({
            value,
            label: t('usage.days', { count: Number(value) }),
          }))}
        />
      }
    >
      <AgentModeSection />
      {usage.isPending ? (
        <ListLoading rows={4} />
      ) : usage.isError ? (
        <LoadError error={usage.error} onRetry={usage.refetch} className="p-0 sm:p-0" />
      ) : usage.data.workspaces.length === 0 ? (
        <EmptyState
          icon={BarChart3}
          titleAs="h2"
          title={t('usage.emptyTitle')}
          description={t('usage.emptyBody')}
          className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
        />
      ) : (
        <Breakdown
          title={t('usage.byWorkspace')}
          nameLabel={t('usage.workspace')}
          rows={usage.data.workspaces.map((row) => ({
            key: row.workspace_id ?? 'instance',
            name:
              row.workspace_name ?? (row.workspace_id ? t('usage.deleted') : t('usage.instance')),
            totals: row,
          }))}
        />
      )}
    </AdminPage>
  )
}
