import { BadgeCheck, Clock3 } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Schemas } from '@/api/client'
import { iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'

export type VerificationState = Schemas['VerificationState']

export function VerificationMark({
  state,
  children,
}: {
  state: VerificationState
  children?: ReactNode
}) {
  const { t } = useTranslation('pages')
  const Icon = state === 'verified' ? BadgeCheck : state === 'expired' ? Clock3 : null

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 text-xs',
        state === 'verified' && 'font-medium text-success-text',
        state === 'expired' && 'font-medium text-warning-text',
        state === 'unverified' && 'text-fg-subtle',
      )}
    >
      {Icon ? <Icon aria-hidden className={cn(iconXs, 'shrink-0')} /> : null}
      {children ?? t(`verification.state.${state}`)}
    </span>
  )
}
