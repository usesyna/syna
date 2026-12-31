import {
  ArrowDownWideNarrow,
  ArrowLeftToLine,
  ArrowRightToLine,
  ArrowUpNarrowWide,
  ChevronLeft,
  ChevronRight,
  ChevronRight as Caret,
  EyeOff,
  Group,
  ListFilter,
  Pin,
  Repeat,
  Settings2,
  Sparkles,
  Trash2,
  Waypoints,
  WrapText,
} from 'lucide-react'
import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  menuItemClasses,
  menuSurfaceClasses,
  useSubMenuOffset,
} from '@/components/ui/DropdownMenu'
import { isAdminRole } from '@/api/hooks'
import { cn } from '@/lib/cn'
import { TypeIcon } from '../components/look'
import { useCanEditView, useDatabaseContext } from '../context'
import { rulesOf } from '../model/statusRules'
import { columnWrapLimit, GROUPABLE_TYPES, NOT_SORTABLE, WRAP_LIMITS } from '../model/types'
import type { Property, PropertyType } from '../model/types'
import { useViewControls } from '../viewContext'
import { FILLABLE, hasInstructions } from './AiPropertyDialog'
import { CONFIGURABLE } from './PropertyDialog'

/** Types a property can change into without new settings. */
export const CONVERTIBLE: PropertyType[] = [
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'person',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
]

interface PropertyMenuProps {
  prop: Property
  onEdit: () => void
  onAggregate: () => void
  onConvert: (type: PropertyType) => void
  onInstructions: () => void
  /** The moves a status allows. */
  onMoves?: () => void
  onInsert: (side: 'left' | 'right') => void
  align?: 'start' | 'end'
}

/** The menu of a column: name, settings, type, sort, filter, group, hide, move, delete. */
export function PropertyMenu({
  prop,
  onEdit,
  onAggregate,
  onConvert,
  onInstructions,
  onMoves,
  onInsert,
  align = 'start',
}: PropertyMenuProps) {
  const { t } = useTranslation('databases')
  const offset = useSubMenuOffset(4)
  const { canEdit, actions, project } = useDatabaseContext()
  const isAdmin = isAdminRole(project.role)
  const moves = rulesOf(prop).length
  // A status with moves is for the admins of the project to change.
  const canChange = canEdit && (!moves || isAdmin)
  // Wrapping, hiding and moving a column change the view shown, the rest the database.
  const canEditView = useCanEditView()
  const controls = useViewControls()
  const { config, visible } = controls
  const [name, setName] = useState(prop.name)
  const isTitle = prop.type === 'title'
  const wrapLimit = columnWrapLimit(config, prop)
  const order = visible.filter((item) => item.type !== 'title').map((item) => item.id)
  const index = order.indexOf(prop.id)

  function rename() {
    const next = name.trim()
    if (next && next !== prop.name) void actions.updateProperty(prop, { name: next })
  }

  function sort(direction: 'ascending' | 'descending') {
    const others = config.sorts.filter((item) => item.property !== prop.id)
    controls.setSorts([{ property: prop.id, direction }, ...others])
  }

  function shift(step: -1 | 1) {
    const target = index + step
    if (target < 0 || target >= order.length) return
    const beforeId = step === -1 ? order[target]! : (order[target + 1] ?? null)
    void actions.updateView(controls.view.id, {
      move_visible_property: { property_id: prop.id, before_id: beforeId },
    })
  }

  return (
    <DropdownMenuContent
      align={align}
      className={cn(
        'max-h-(--radix-dropdown-menu-content-available-height) overflow-y-auto',
        canEditView && wrapLimit !== undefined ? 'w-72' : 'w-60',
      )}
      onCloseAutoFocus={(event) => event.preventDefault()}
    >
      {canEdit ? (
        <div className="p-1 pb-1.5">
          <input
            aria-label={t('property.name')}
            value={name}
            maxLength={100}
            onChange={(event) => setName(event.target.value)}
            onBlur={rename}
            onKeyDown={(event) => {
              event.stopPropagation()
              if (event.key === 'Enter') {
                event.preventDefault()
                rename()
                ;(event.currentTarget.closest('[role=menu]') as HTMLElement | null)?.focus()
              }
            }}
            className="h-(--control-sm) w-full rounded-sm border border-border-control bg-surface px-2 text-sm font-medium caret-accent outline-none focus-visible:border-focus"
          />
        </div>
      ) : (
        <div className="flex items-center gap-2 px-2 py-1.5 text-xs font-semibold text-fg-subtle">
          <TypeIcon type={prop.type} />
          {t(`types.${prop.type}`)}
        </div>
      )}
      {canChange && CONFIGURABLE.has(prop.type) ? (
        <DropdownMenuItem icon={<Settings2 aria-hidden />} onSelect={onEdit}>
          {t('property.edit')}
        </DropdownMenuItem>
      ) : null}
      {onMoves && prop.type === 'status' && !prop.synced && ((canEdit && isAdmin) || moves) ? (
        <DropdownMenuItem icon={<Waypoints aria-hidden />} onSelect={onMoves}>
          {t(canChange ? 'moves.menu' : 'moves.see')}
        </DropdownMenuItem>
      ) : null}
      {canEdit && FILLABLE.has(prop.type) ? (
        <DropdownMenuItem icon={<Sparkles aria-hidden />} onSelect={onInstructions}>
          {t(hasInstructions(prop) ? 'ai.change' : 'ai.set')}
        </DropdownMenuItem>
      ) : null}
      {canEdit && prop.type === 'relation' ? (
        <DropdownMenuItem icon={<TypeIcon type="rollup" />} onSelect={onAggregate}>
          {t('property.aggregate')}
        </DropdownMenuItem>
      ) : null}
      {canChange && !isTitle && !prop.synced && CONVERTIBLE.includes(prop.type) ? (
        <MenuPrimitive.Sub>
          <MenuPrimitive.SubTrigger className={cn(menuItemClasses, 'data-[state=open]:bg-muted')}>
            <Repeat aria-hidden />
            <span className="min-w-0 flex-1 truncate">{t('property.changeType')}</span>
            <span className="text-xs text-fg-subtle">{t(`types.${prop.type}`)}</span>
            <Caret aria-hidden className="size-3.5" />
          </MenuPrimitive.SubTrigger>
          <MenuPrimitive.Portal>
            <MenuPrimitive.SubContent
              sideOffset={offset}
              collisionPadding={8}
              className={cn(menuSurfaceClasses, 'min-w-48')}
            >
              {CONVERTIBLE.filter((type) => type !== prop.type).map((type) => (
                <DropdownMenuItem
                  key={type}
                  icon={<TypeIcon type={type} />}
                  onSelect={() => onConvert(type)}
                >
                  {t(`types.${type}`)}
                </DropdownMenuItem>
              ))}
            </MenuPrimitive.SubContent>
          </MenuPrimitive.Portal>
        </MenuPrimitive.Sub>
      ) : null}
      {canEdit ? <DropdownMenuSeparator /> : null}
      {!NOT_SORTABLE.has(prop.type) ? (
        <>
          <DropdownMenuItem
            icon={<ArrowUpNarrowWide aria-hidden />}
            onSelect={() => sort('ascending')}
          >
            {t('sort.ascending')}
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<ArrowDownWideNarrow aria-hidden />}
            onSelect={() => sort('descending')}
          >
            {t('sort.descending')}
          </DropdownMenuItem>
        </>
      ) : null}
      <DropdownMenuItem
        icon={<ListFilter aria-hidden />}
        disabled={controls.filterSavePending}
        onSelect={() => controls.addFilter(prop.id)}
      >
        {t('filter.byProperty')}
      </DropdownMenuItem>
      {GROUPABLE_TYPES.has(prop.type) ? (
        <DropdownMenuItem
          icon={<Group aria-hidden />}
          onSelect={() => controls.setAdhoc({ group_by: prop.id })}
        >
          {t('group.byProperty')}
        </DropdownMenuItem>
      ) : null}
      {canEditView && wrapLimit !== undefined ? (
        <>
          <DropdownMenuSeparator />
          <div className="px-2 py-1">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <span className="flex items-center gap-2 font-medium">
                <WrapText aria-hidden className="size-3.5 text-fg-subtle" />
                {t('property.wrap')}
              </span>
              <MenuPrimitive.RadioGroup
                aria-label={t('property.wrapLines')}
                value={String(wrapLimit)}
                className="inline-flex gap-0.5 rounded-sm bg-muted p-0.5"
              >
                {WRAP_LIMITS.map((limit) => (
                  <MenuPrimitive.RadioItem
                    key={limit}
                    value={String(limit)}
                    onSelect={(event) => {
                      event.preventDefault()
                      if (config.property_wrap_limits[prop.id] === limit) return
                      void actions.updateView(controls.view.id, {
                        set_property_wrap_limit: { property_id: prop.id, limit },
                      })
                    }}
                    className="grid h-6 min-w-7 cursor-pointer place-items-center rounded-xs px-1.5 text-xs font-semibold text-fg-muted outline-none hover:text-fg data-[state=checked]:bg-raised data-[state=checked]:text-fg data-[state=checked]:shadow-control data-highlighted:shadow-focus"
                  >
                    {limit === 'all' ? t('property.wrapAll') : limit}
                  </MenuPrimitive.RadioItem>
                ))}
              </MenuPrimitive.RadioGroup>
            </div>
            <p className="mt-1 text-xs text-fg-subtle">{t('property.wrapHelp')}</p>
          </div>
        </>
      ) : null}
      {canEditView && controls.view.layout === 'table' && (!isTitle || config.frozen) ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            icon={<Pin aria-hidden />}
            onSelect={() =>
              controls.saveConfig({
                frozen: isTitle || config.frozen === prop.id ? null : prop.id,
              })
            }
          >
            {t(isTitle || config.frozen === prop.id ? 'property.unfreeze' : 'property.freeze')}
          </DropdownMenuItem>
        </>
      ) : null}
      {canEditView && !isTitle ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            icon={<EyeOff aria-hidden />}
            onSelect={() =>
              void actions.updateView(controls.view.id, {
                set_property_visibility: { property_id: prop.id, visible: false },
              })
            }
          >
            {t('property.hide')}
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<ChevronLeft aria-hidden />}
            disabled={index <= 0}
            onSelect={() => shift(-1)}
          >
            {t('property.moveLeft')}
          </DropdownMenuItem>
          <DropdownMenuItem
            icon={<ChevronRight aria-hidden />}
            disabled={index === -1 || index >= order.length - 1}
            onSelect={() => shift(1)}
          >
            {t('property.moveRight')}
          </DropdownMenuItem>
        </>
      ) : null}
      {canEdit ? (
        <>
          <DropdownMenuSeparator />
          {!isTitle ? (
            <DropdownMenuItem
              icon={<ArrowLeftToLine aria-hidden />}
              onSelect={() => onInsert('left')}
            >
              {t('property.insertLeft')}
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem
            icon={<ArrowRightToLine aria-hidden />}
            onSelect={() => onInsert('right')}
          >
            {t('property.insertRight')}
          </DropdownMenuItem>
        </>
      ) : null}
      {canChange && !isTitle ? (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            danger
            icon={<Trash2 aria-hidden />}
            onSelect={() => void actions.deleteProperty(prop)}
          >
            {t('property.delete')}
          </DropdownMenuItem>
        </>
      ) : null}
    </DropdownMenuContent>
  )
}
