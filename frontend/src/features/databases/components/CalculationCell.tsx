import { ChevronDown } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import { calculationsFor, showCalculation } from '../model/calculations'
import type { CalculationFunction, CalculationResult } from '../model/calculations'
import type { Property } from '../model/types'

/** What a calculation shows: its value, a calm sentence, or a dash. */
export function CalculationValue({
  prop,
  result,
  loading,
  className,
}: {
  prop: Pick<Property, 'type' | 'config'>
  /** The result for the function chosen, when the server has answered for it. */
  result: CalculationResult | undefined
  loading?: boolean
  className?: string
}) {
  const { t, i18n } = useTranslation('databases')
  if (!result) {
    // Still on its way, or not to be had: a quiet placeholder, never a wrong number.
    return loading ? (
      <Skeleton className={cn('h-3 w-8', className)} />
    ) : (
      <span className={cn('text-fg-disabled', className)}>–</span>
    )
  }
  const shown = showCalculation(result, prop, i18n.language)
  if (shown.kind === 'too_large') {
    return (
      <Tooltip content={t('calc.tooLargeHelp')}>
        <span className={cn('min-w-0 truncate text-xs text-fg-subtle italic', className)}>
          {t('cell.tooLarge')}
        </span>
      </Tooltip>
    )
  }
  if (shown.kind === 'none') {
    return (
      <span aria-label={t('calc.noValue')} className={cn('text-fg-disabled', className)}>
        –
      </span>
    )
  }
  return (
    <span className={cn('min-w-0 truncate text-fg tabular-nums', className)}>
      {shown.unit === 'days' ? t('calc.days', { count: Number(result.value) }) : shown.text}
    </span>
  )
}

/**
 * One cell of the row under a table: "Calculate" for editors where nothing is
 * chosen, otherwise the function's name and its value. Readers see the values
 * and cannot change the choice.
 */
export function CalculationCell({
  prop,
  fn,
  result,
  loading,
  canEdit,
  onChoose,
}: {
  prop: Property
  fn: string | undefined
  result: CalculationResult | undefined
  loading: boolean
  canEdit: boolean
  onChoose: (fn: CalculationFunction | 'none') => void
}) {
  const { t } = useTranslation('databases')
  // A result of a previous choice is not this one's: wait for the numbers of the function shown.
  const own = result && result.function === fn ? result : undefined
  const body = fn ? (
    <span className="flex min-w-0 items-baseline gap-1.5">
      <span className="shrink-0 text-2xs font-semibold tracking-wide text-fg-subtle uppercase">
        {t(`calc.fn.${fn as CalculationFunction}`, { defaultValue: fn })}
      </span>
      <CalculationValue prop={prop} result={own} loading={loading} />
    </span>
  ) : (
    <span className="flex items-center gap-1 text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-hover/calc:opacity-100 group-focus-within/calc:opacity-100 pointer-coarse:opacity-100">
      {t('calc.calculate')}
      <ChevronDown aria-hidden className="size-3" />
    </span>
  )
  if (!canEdit) {
    return fn ? <div className="flex h-full min-w-0 items-center px-2 text-xs">{body}</div> : null
  }
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('calc.menuLabel', { name: prop.name })}
          className="flex h-full min-w-0 cursor-pointer items-center px-2 text-left text-xs transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none data-[state=open]:bg-subtle"
        >
          {body}
        </button>
      </DropdownMenuTrigger>
      <CalculationMenu prop={prop} fn={fn} onChoose={onChoose} />
    </DropdownMenu>
  )
}

/** The choices for a property: none, then the functions that fit its type. */
export function CalculationMenu({
  prop,
  fn,
  onChoose,
}: {
  prop: Property
  fn: string | undefined
  onChoose: (fn: CalculationFunction | 'none') => void
}) {
  const { t } = useTranslation('databases')
  return (
    <DropdownMenuContent align="start" className="max-h-80 w-56 overflow-auto">
      <DropdownMenuLabel>{t('calc.title', { name: prop.name })}</DropdownMenuLabel>
      <DropdownMenuRadioGroup
        value={fn ?? 'none'}
        onValueChange={(value) => onChoose(value as CalculationFunction | 'none')}
      >
        <DropdownMenuRadioItem value="none">{t('calc.none')}</DropdownMenuRadioItem>
        {calculationsFor(prop.type).map((option) => (
          <DropdownMenuRadioItem key={option} value={option}>
            {t(`calc.fn.${option}`)}
          </DropdownMenuRadioItem>
        ))}
      </DropdownMenuRadioGroup>
    </DropdownMenuContent>
  )
}
