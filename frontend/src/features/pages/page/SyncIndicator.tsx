import { Check, CloudOff, Eye, Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { iconXs } from '@/components/ui/icon'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/cn'
import type { SyncStatus } from './syncStatus'

/** A quiet line near the title: whether what was typed is safe. */
export function SyncIndicator({ status, readOnly }: { status: SyncStatus; readOnly: boolean }) {
  const { t } = useTranslation('pages')

  let icon: ReactNode
  let label: string
  let tone = 'text-fg-subtle'
  // A reader has nothing to save: only a lost connection is worth saying.
  if (
    readOnly &&
    (status.kind === 'saved' || status.kind === 'saving' || status.kind === 'loading')
  ) {
    icon = <Eye aria-hidden className={iconXs} />
    label = t('status.readOnly')
  } else {
    switch (status.kind) {
      case 'loading':
        icon = <Spinner className="size-2.5" />
        label = t('status.connecting')
        break
      case 'saving':
        icon = <Spinner className="size-2.5" />
        label = t('status.saving')
        break
      case 'saved':
        icon = <Check aria-hidden className={iconXs} />
        label = t('status.saved')
        break
      case 'offline':
        icon = <CloudOff aria-hidden className={iconXs} />
        label = status.unsent ? t('status.offlineUnsent') : t('status.offline')
        tone = 'text-warning-text'
        break
      case 'unauthenticated':
      case 'forbidden':
        icon = <Lock aria-hidden className={iconXs} />
        label = t('status.stopped')
        tone = 'text-danger-text'
        break
    }
  }

  return (
    <span
      role="status"
      title={readOnly ? t('status.readOnlyHelp') : undefined}
      className={cn('inline-flex items-center gap-1 align-middle whitespace-nowrap', tone)}
    >
      {icon}
      {label}
    </span>
  )
}
