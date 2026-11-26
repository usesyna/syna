import { X } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { formatNumber } from '@/lib/format'
import { useBytes } from './marks'

/**
 * The glass bar of a selection, at the foot of the sheet: how many files and how
 * much, and what can be done to all of them at once.
 */
export function BulkBar({
  count,
  bytes,
  children,
  onClear,
}: {
  count: number
  bytes: number
  children: ReactNode
  onClear: () => void
}) {
  const { t, i18n } = useTranslation('files')
  const size = useBytes()
  if (!count) return null
  return (
    <div className="pointer-events-none sticky bottom-6 z-(--z-float) mt-6 flex justify-center px-4 max-[820px]:bottom-3 max-[820px]:px-2">
      <div
        role="toolbar"
        aria-label={t('library.bulk.label')}
        className="glass pointer-events-auto flex max-w-full items-center gap-1 rounded-lg py-1.5 pr-1.5 pl-3.5 text-sm anim-pop max-[820px]:w-full max-[820px]:flex-wrap max-[820px]:[&_kbd]:hidden"
      >
        <span className="font-semibold tabular-nums">
          {t('library.bulk.count', { count, formatted: formatNumber(count, i18n.language) })}
        </span>
        <span className="mr-2.5 text-fg-subtle tabular-nums">{size(bytes)}</span>
        {children}
        <IconButton
          label={t('library.bulk.clear')}
          shortcut="Esc"
          icon={<X aria-hidden />}
          onClick={onClear}
          className="max-[820px]:ml-auto"
        />
      </div>
    </div>
  )
}

/** The thin line between the gentle actions of the bar and the trash. */
export function BulkDivider() {
  return <span aria-hidden className="mx-1 h-5 w-px bg-glass-divider max-[820px]:hidden" />
}
