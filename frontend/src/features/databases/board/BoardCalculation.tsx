import { ChevronRight, Sigma } from 'lucide-react'
import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  menuItemClasses,
  menuSurfaceClasses,
  useSubMenuOffset,
} from '@/components/ui/DropdownMenu'
import { cn } from '@/lib/cn'
import { useCalculations } from '../api'
import { CalculationValue } from '../components/CalculationCell'
import { TypeIcon } from '../components/look'
import { useCanEditView, useDatabaseContext } from '../context'
import { calculationsFor, groupResults, usableCalculations } from '../model/calculations'
import type { CalculationFunction } from '../model/calculations'
import type { Property } from '../model/types'
import { useViewControls } from '../viewContext'

/**
 * The calculation of a board: one function over one property, shown in the
 * header of each column for the cards in it. It is kept in the view's
 * `calculations`, as the table keeps its own; a board has room for one.
 */
export function useBoardCalculation() {
  const { database } = useDatabaseContext()
  const controls = useViewControls()
  const { config, visible, spec, saved } = controls
  const map = useMemo(
    () => usableCalculations(config.calculations, visible),
    [config.calculations, visible],
  )
  // The first of the view's properties that has one.
  const chosen = visible.find((prop) => map[prop.id])
  const query = useCalculations(database.id, spec, chosen ? { [chosen.id]: map[chosen.id]! } : {})
  return {
    prop: chosen,
    fn: chosen ? map[chosen.id] : undefined,
    query,
    choose: (prop: Property | null, fn: CalculationFunction | 'none') => {
      // Other calculations of the view are kept, except where a board would show two.
      const rest = Object.fromEntries(Object.entries(saved.calculations).filter(([id]) => !map[id]))
      controls.saveConfig({
        calculations: prop && fn !== 'none' ? { ...rest, [prop.id]: fn } : rest,
      })
    },
  }
}

/** The calculation line under the name of a column: the function, its property and the value. */
export function BoardCalculationLine({ groupKey }: { groupKey: string | null }) {
  const { t } = useTranslation('databases')
  const canEdit = useCanEditView()
  const { prop, fn, query } = useBoardCalculation()
  if (!prop || !fn) return null
  const result = groupResults(query.data, groupKey)?.find(
    (item) => item.property === prop.id && item.function === fn,
  )
  return (
    <p
      className={cn(
        'flex min-w-0 items-baseline gap-1.5 px-1.5 pb-1 text-xs',
        !canEdit && 'pb-1.5',
      )}
    >
      <span className="shrink-0 text-2xs font-semibold tracking-wide text-fg-subtle uppercase">
        {t(`calc.fn.${fn as CalculationFunction}`, { defaultValue: fn })}
      </span>
      <span className="min-w-0 truncate text-fg-subtle">{prop.name}</span>
      <CalculationValue prop={prop} result={result} loading={query.isFetching} />
    </p>
  )
}

/** "Calculate" in the menu of a column: the properties, each with the functions that fit it. */
export function BoardCalculationMenu() {
  const { t } = useTranslation('databases')
  const offset = useSubMenuOffset()
  const { prop: chosenProp, fn, choose } = useBoardCalculation()
  const { visible } = useViewControls()
  return (
    <>
      <DropdownMenuLabel>{t('calc.board')}</DropdownMenuLabel>
      {visible.map((prop) => (
        <MenuPrimitive.Sub key={prop.id}>
          <MenuPrimitive.SubTrigger className={menuItemClasses}>
            <TypeIcon type={prop.type} />
            <span className="min-w-0 flex-1 truncate">{prop.name}</span>
            {chosenProp?.id === prop.id && fn ? (
              <span className="text-xs text-fg-subtle">
                {t(`calc.fn.${fn as CalculationFunction}`, { defaultValue: fn })}
              </span>
            ) : null}
            <ChevronRight aria-hidden className="size-3.5 text-fg-subtle" />
          </MenuPrimitive.SubTrigger>
          <MenuPrimitive.Portal>
            <MenuPrimitive.SubContent
              sideOffset={offset}
              collisionPadding={8}
              className={cn(menuSurfaceClasses, 'max-h-80 w-52 overflow-auto')}
            >
              <MenuPrimitive.RadioGroup
                value={chosenProp?.id === prop.id && fn ? fn : 'none'}
                onValueChange={(value) => choose(prop, value as CalculationFunction | 'none')}
              >
                {(['none', ...calculationsFor(prop.type)] as const).map((option) => (
                  <MenuPrimitive.RadioItem key={option} value={option} className={menuItemClasses}>
                    <span className="min-w-0 flex-1 truncate">
                      {option === 'none' ? t('calc.none') : t(`calc.fn.${option}`)}
                    </span>
                    <MenuPrimitive.ItemIndicator className="text-secondary-text">
                      •
                    </MenuPrimitive.ItemIndicator>
                  </MenuPrimitive.RadioItem>
                ))}
              </MenuPrimitive.RadioGroup>
            </MenuPrimitive.SubContent>
          </MenuPrimitive.Portal>
        </MenuPrimitive.Sub>
      ))}
      {chosenProp ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => choose(null, 'none')}>
            {t('calc.remove')}
          </DropdownMenuItem>
        </>
      ) : null}
    </>
  )
}

/** The quiet trigger beside a column's count, for editors: it opens the same menu. */
export function BoardCalculationButton() {
  const { t } = useTranslation('databases')
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('calc.boardButton')}
          className="grid size-6 cursor-pointer place-items-center rounded-sm text-fg-subtle opacity-0 transition-colors group-hover/column:opacity-100 hover:bg-muted hover:text-fg focus-visible:opacity-100 focus-visible:shadow-focus focus-visible:outline-none data-[state=open]:opacity-100 pointer-coarse:opacity-100"
        >
          <Sigma aria-hidden className="size-3.5" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-96 w-60 overflow-auto">
        <BoardCalculationMenu />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
