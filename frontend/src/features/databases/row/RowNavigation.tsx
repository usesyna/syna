import { ChevronDown, ChevronUp } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import type { RowPosition } from './navigation'

export function RowNavigation({
  position,
  onStep,
  showPosition = false,
}: {
  position: RowPosition
  onStep: (direction: -1 | 1) => void
  showPosition?: boolean
}) {
  const { t } = useTranslation('databases')
  return (
    <div className="flex shrink-0 items-center gap-0.5">
      <IconButton
        size="sm"
        label={t('row.previous')}
        shortcut="↑"
        disabled={!position.previous}
        icon={<ChevronUp aria-hidden />}
        onClick={() => onStep(-1)}
      />
      <IconButton
        size="sm"
        label={t('row.next')}
        shortcut="↓"
        disabled={!position.next}
        icon={<ChevronDown aria-hidden />}
        onClick={() => onStep(1)}
      />
      {showPosition && position.index >= 0 ? (
        <span
          aria-live="polite"
          className="px-1 text-xs whitespace-nowrap text-fg-subtle tabular-nums"
        >
          {t('row.position', { position: position.index + 1, total: position.count })}
        </span>
      ) : null}
    </div>
  )
}
