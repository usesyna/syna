import { UserPlus } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'

type Gain = Schemas['AudienceGain']

/** Who gains access, by role and clearance and never by name: the same rows everywhere. */
export function GainedRows({
  workspaceId,
  gained,
  className,
}: {
  workspaceId: string
  gained: Gain[]
  className?: string
}) {
  const { t } = useTranslation()
  const levels = useLevels(workspaceId).data ?? []
  if (gained.length === 0) return null
  const reach = (rank: number) => {
    const reachable = levels.filter((item) => item.rank <= rank)
    const top = reachable[reachable.length - 1]
    return reachable.length === levels.length || !top
      ? t('widening.everyLevel')
      : t('widening.upTo', { level: levelName(top, t) })
  }
  return (
    <ul
      className={cn(
        'grid gap-1 rounded-md border border-border bg-subtle px-3 py-2 text-sm',
        className,
      )}
    >
      {gained.map((group) => (
        <li key={`${group.role}-${group.clearance_rank}`} className="flex items-baseline gap-3">
          <span className="font-medium text-fg">{t(`roles.${group.role}`)}</span>
          <span className="text-fg-muted">{reach(group.clearance_rank)}</span>
          <span className="ml-auto font-semibold text-fg tabular-nums">{group.count}</span>
        </li>
      ))}
    </ul>
  )
}

/**
 * What moving content to another project changes: who reads it afterwards that could not
 * before. The dry run of the move fills it; `what` names the thing, such as "this page".
 */
export function MoveAudience({
  workspaceId,
  change,
  what,
  loading,
  error,
}: {
  workspaceId: string
  change: Schemas['ContentMoveChange'] | null | undefined
  what: string
  loading: boolean
  error: unknown
}) {
  const { t } = useTranslation()
  if (error) return <FormAlert>{errorMessage(error)}</FormAlert>
  if (loading || change === undefined) {
    return (
      <div aria-busy className="grid gap-2">
        <span className="sr-only">{t('widening.loading')}</span>
        <Skeleton className="w-3/4" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  if (!change?.widening) return null
  return (
    <section aria-live="polite" className="grid gap-2 text-sm">
      <h3 className="flex items-start gap-2 font-semibold text-fg">
        <UserPlus aria-hidden className={`${iconSm} mt-0.5 shrink-0`} />
        {change.gained_total > 0
          ? t('widening.moveGain', { count: change.gained_total, what })
          : t('widening.moveGainLater', { what })}
      </h3>
      <GainedRows workspaceId={workspaceId} gained={change.gained_access} />
    </section>
  )
}
