import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Eye,
  EyeOff,
  Group,
  ListFilter,
  Lock,
  PaintBucket,
  Plus,
  Search,
  Settings2,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import { useSearchParams } from 'react-router'
import { TypeIcon } from '../components/look'
import { useCanAddRows, useCanEditView, useDatabaseContext } from '../context'
import { countLeaves } from '../model/filters'
import {
  DATE_TYPES,
  GROUPABLE_TYPES,
  subItemsOf,
  GROUP_DATES_BY,
  NOT_SORTABLE,
  PAGE_COVER,
  ROW_LIMITS,
  ROW_OPEN_MODES,
} from '../model/types'
import { rowPageLayouts } from '@/features/pages/page/display'
import type { Database, Property, RowOpenMode, Sort } from '../model/types'
import { needsFilterReview } from '../model/viewState'
import { useNewRow } from '../useNewRow'
import { useViewControls } from '../viewContext'
import { FilterBuilder } from './FilterBuilder'
import { LAYOUT_ICONS, LAYOUTS } from './layouts'
import { uniquePropertyName } from '../properties/names'
import { ColorRulesDialog } from './ColorRulesDialog'
import { RowAccessDialog } from './RowAccessDialog'
import { TaskSettings } from './TaskSettings'
import { TemplatesMenu } from './TemplatesMenu'

const toolClasses =
  'text-fg-subtle aria-expanded:bg-muted aria-expanded:text-fg data-[active=true]:text-secondary-text'

/**
 * Filter, sort, group, search, properties and layout options of the open view, and New.
 * `embedded` is a view shown in a document: the view is not the page's own, so there is
 * no search, and New stays quiet beside the page's text.
 */
export function Toolbar({
  embedded = false,
  chartSettings,
}: {
  embedded?: boolean
  chartSettings?: { open: boolean; onToggle: () => void }
} = {}) {
  const { t } = useTranslation('databases')
  const canAddRows = useCanAddRows()
  const canEditView = useCanEditView()
  const controls = useViewControls()
  const { config, view } = controls
  const { filterOpen, setFilterOpen } = controls
  const newRow = useNewRow()

  const filters = countLeaves(config.filter)
  const sorts = config.sorts.length

  return (
    <div
      className="flex min-h-11 flex-wrap items-center gap-1 py-1.5 max-sm:gap-x-0 narrow:max-md:gap-x-0"
      role="toolbar"
      aria-label={t('toolbar.label')}
    >
      {embedded ? null : <SearchBox />}
      <Popover open={filterOpen} onOpenChange={setFilterOpen}>
        <PopoverTrigger asChild>
          <Button
            size="sm"
            variant="ghost"
            className={toolClasses}
            data-active={filters > 0}
            disabled={controls.filterSavePending}
          >
            <ListFilter aria-hidden className="size-3.5" />
            <span className="max-sm:sr-only narrow:max-md:sr-only">{t('toolbar.filter')}</span>
            {filters ? <span className="tabular-nums">{filters}</span> : null}
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-[min(44rem,calc(100vw-1rem))]">
          <FilterBuilder thisPage filter={config.filter} onChange={controls.setFilter} />
          {canEditView && needsFilterReview(controls.adhoc) ? (
            <Button
              size="sm"
              variant="secondary"
              className="mt-2"
              onClick={() => {
                controls.setFilter(config.filter)
                setFilterOpen(false)
              }}
            >
              {t('filter.confirmReview')}
            </Button>
          ) : null}
        </PopoverContent>
      </Popover>
      {view.layout === 'chart' ? null : (
        <Popover>
          <PopoverTrigger asChild>
            <Button size="sm" variant="ghost" className={toolClasses} data-active={sorts > 0}>
              <ArrowUpDown aria-hidden className="size-3.5" />
              <span className="max-sm:sr-only narrow:max-md:sr-only">{t('toolbar.sort')}</span>
              {sorts ? <span className="tabular-nums">{sorts}</span> : null}
            </Button>
          </PopoverTrigger>
          <PopoverContent align="start" className="w-[min(28rem,calc(100vw-1rem))]">
            <SortBuilder sorts={config.sorts} onChange={controls.setSorts} />
          </PopoverContent>
        </Popover>
      )}
      {view.layout === 'table' ||
      view.layout === 'board' ||
      view.layout === 'list' ||
      view.layout === 'gallery' ? (
        <GroupMenu />
      ) : null}
      {view.layout === 'chart' ? (
        canEditView && chartSettings ? (
          <Button
            size="sm"
            variant="ghost"
            className={toolClasses}
            aria-expanded={chartSettings.open}
            onClick={chartSettings.onToggle}
          >
            <SlidersHorizontal aria-hidden className="size-3.5" />
            {t('layouts.chart')}
          </Button>
        ) : null
      ) : (
        <PropertiesMenu />
      )}
      <SettingsMenu />
      <span className="flex-1" />
      {canAddRows && view.layout !== 'chart' ? (
        <div className="flex items-center">
          <Button
            size="sm"
            variant={embedded ? 'ghost' : 'primary'}
            className="rounded-r-none"
            onClick={() => newRow()}
          >
            <Plus aria-hidden className="size-3.5" />
            {t('rows.new')}
          </Button>
          <TemplatesMenu quiet={embedded} onPick={(templateId) => newRow({ templateId })} />
        </div>
      ) : null}
    </div>
  )
}

function SearchBox() {
  const { t } = useTranslation('databases')
  const [params, setParams] = useSearchParams()
  const [text, setText] = useState(params.get('q') ?? '')
  const [open, setOpen] = useState(Boolean(params.get('q')))
  const field = useRef<HTMLInputElement>(null)
  const setParamsRef = useRef(setParams)
  useEffect(() => {
    setParamsRef.current = setParams
  }, [setParams])
  // Only the search itself is written, onto the link as it is now: other changes made
  // meanwhile (a sort, a filter) stay.
  useEffect(() => {
    const timer = setTimeout(() => {
      const live = new URLSearchParams(window.location.search)
      const wanted = text.trim()
      if ((live.get('q') ?? '') === wanted) return
      if (wanted) live.set('q', wanted)
      else live.delete('q')
      setParamsRef.current(live, { replace: true })
    }, 200)
    return () => clearTimeout(timer)
  }, [text])
  if (!open) {
    return (
      <IconButton
        size="sm"
        label={t('toolbar.search')}
        icon={<Search aria-hidden className="size-3.5" />}
        onClick={() => {
          setOpen(true)
          requestAnimationFrame(() => field.current?.focus())
        }}
        className="text-fg-subtle"
      />
    )
  }
  return (
    <span className="relative inline-flex items-center">
      <Search aria-hidden className="pointer-events-none absolute left-2 size-3.5 text-fg-subtle" />
      <input
        ref={field}
        type="search"
        aria-label={t('toolbar.search')}
        value={text}
        placeholder={t('toolbar.searchPlaceholder')}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => {
          if (!text) setOpen(false)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            setText('')
            setOpen(false)
          }
        }}
        className="h-(--control-sm) w-44 rounded-sm border border-border-control bg-surface pr-7 pl-7 text-sm caret-accent outline-none focus-visible:border-focus [&::-webkit-search-cancel-button]:appearance-none"
      />
      {text ? (
        <button
          type="button"
          aria-label={t('toolbar.clearSearch')}
          onClick={() => setText('')}
          className="absolute right-1.5 grid size-4 cursor-pointer place-items-center text-fg-subtle hover:text-fg"
        >
          <X aria-hidden className="size-3" />
        </button>
      ) : null}
    </span>
  )
}

/** Sorts in order of importance: the first decides, the next break ties. */
export function SortBuilder({
  sorts,
  onChange,
}: {
  sorts: Sort[]
  onChange: (sorts: Sort[]) => void
}) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const sortable = database.properties.filter((prop) => !NOT_SORTABLE.has(prop.type))
  const unused = sortable.filter((prop) => !sorts.some((sort) => sort.property === prop.id))
  const move = (from: number, to: number) => {
    const next = [...sorts]
    const [item] = next.splice(from, 1)
    next.splice(to, 0, item!)
    onChange(next)
  }
  return (
    <div className="grid gap-2" role="group" aria-label={t('sort.title')}>
      {sorts.length === 0 ? <p className="px-1 text-sm text-fg-subtle">{t('sort.empty')}</p> : null}
      <ol className="grid gap-1.5">
        {sorts.map((sort, index) => (
          <li key={`${sort.property}-${index}`} className="flex items-center gap-1.5">
            <span className="w-12 shrink-0 pl-1 text-sm text-fg-subtle">
              {index === 0 ? t('sort.by') : t('sort.then')}
            </span>
            <Select
              aria-label={t('sort.property')}
              value={sort.property}
              onChange={(event) =>
                onChange(
                  sorts.map((item, i) =>
                    i === index ? { ...item, property: event.target.value } : item,
                  ),
                )
              }
              className="min-w-0 flex-1 [&_select]:h-(--control-sm) [&_select]:text-sm"
            >
              {sortable
                .filter((prop) => prop.id === sort.property || unused.includes(prop))
                .map((prop) => (
                  <option key={prop.id} value={prop.id}>
                    {prop.name}
                  </option>
                ))}
            </Select>
            <Select
              aria-label={t('sort.direction')}
              value={sort.direction}
              onChange={(event) =>
                onChange(
                  sorts.map((item, i) =>
                    i === index
                      ? { ...item, direction: event.target.value as Sort['direction'] }
                      : item,
                  ),
                )
              }
              className="w-36 shrink-0 [&_select]:h-(--control-sm) [&_select]:text-sm"
            >
              <option value="ascending">{t('sort.ascendingShort')}</option>
              <option value="descending">{t('sort.descendingShort')}</option>
            </Select>
            <IconButton
              size="sm"
              label={t('sort.up')}
              icon={<ArrowUp aria-hidden className="size-3.5" />}
              disabled={index === 0}
              onClick={() => move(index, index - 1)}
            />
            <IconButton
              size="sm"
              label={t('sort.down')}
              icon={<ArrowDown aria-hidden className="size-3.5" />}
              disabled={index === sorts.length - 1}
              onClick={() => move(index, index + 1)}
            />
            <IconButton
              size="sm"
              label={t('sort.remove')}
              icon={<Trash2 aria-hidden className="size-3.5" />}
              onClick={() => onChange(sorts.filter((_, i) => i !== index))}
            />
          </li>
        ))}
      </ol>
      <div className="flex gap-1">
        {unused.length ? (
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onChange([...sorts, { property: unused[0]!.id, direction: 'ascending' }])
            }
          >
            <Plus aria-hidden className="size-3.5" />
            {t('sort.add')}
          </Button>
        ) : null}
        {sorts.length ? (
          <Button size="sm" variant="ghost" className="ml-auto" onClick={() => onChange([])}>
            {t('sort.clear')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function GroupMenu() {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const controls = useViewControls()
  const { config, view } = controls
  const groupable = database.properties.filter((prop) => GROUPABLE_TYPES.has(prop.type))
  const current = groupable.find((prop) => prop.id === config.group_by)
  const canEditView = useCanEditView()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="ghost" className={toolClasses} data-active={Boolean(current)}>
          <Group aria-hidden className="size-3.5" />
          <span className="max-w-36 truncate max-sm:sr-only narrow:max-md:sr-only">
            {current ? t('toolbar.groupedBy', { name: current.name }) : t('toolbar.group')}
          </span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuLabel>{t('group.title')}</DropdownMenuLabel>
        {groupable.length === 0 ? (
          <p className="px-2 pb-2 text-xs text-fg-subtle">{t('group.nothing')}</p>
        ) : null}
        {groupable.map((prop) => (
          <DropdownMenuItem
            key={prop.id}
            icon={<TypeIcon type={prop.type} />}
            end={prop.id === config.group_by ? '✓' : undefined}
            onSelect={() => controls.setAdhoc({ group_by: prop.id })}
          >
            {prop.name}
          </DropdownMenuItem>
        ))}
        {current && DATE_TYPES.has(current.type) && canEditView ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>{t('group.datesBy')}</DropdownMenuLabel>
            {GROUP_DATES_BY.map((by) => (
              <DropdownMenuItem
                key={by}
                end={by === config.group_dates_by ? '✓' : undefined}
                onSelect={() =>
                  controls.saveConfig({ group_dates_by: by, group_order: [], hidden_groups: [] })
                }
              >
                {t(`group.dates.${by}`)}
              </DropdownMenuItem>
            ))}
          </>
        ) : null}
        {current && view.layout !== 'board' ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              icon={<X aria-hidden />}
              onSelect={() => controls.setAdhoc({ group_by: null })}
            >
              {t('group.remove')}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function PropertiesMenu() {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const canEdit = useCanEditView()
  const controls = useViewControls()
  const { visible } = controls
  // The list keeps the order it had when the panel opened, so a toggle never moves a row.
  const [order, setOrder] = useState<string[]>([])
  if (!canEdit) return null
  const shownIds = new Set(visible.map((prop) => prop.id))
  const byId = new Map(database.properties.map((prop) => [prop.id, prop]))
  const hiddenCount = database.properties.filter(
    (prop) => prop.type !== 'title' && !shownIds.has(prop.id),
  ).length
  const baseOrder = [
    ...visible.map((prop) => prop.id),
    ...database.properties
      .filter((prop) => prop.type !== 'title' && !shownIds.has(prop.id))
      .map((prop) => prop.id),
  ]
  const kept = order.filter((id) => byId.has(id))
  const list = [...kept, ...baseOrder.filter((id) => !kept.includes(id))]
    .map((id) => byId.get(id))
    .filter((prop): prop is Property => Boolean(prop))
  const shownInList = list.filter((prop) => shownIds.has(prop.id))
  const move = (prop: Property, beforeId: string | null) => {
    const rest = list.filter((item) => item.id !== prop.id).map((item) => item.id)
    const at = beforeId === null ? rest.length : rest.indexOf(beforeId)
    setOrder([...rest.slice(0, at), prop.id, ...rest.slice(at)])
    void actions.updateView(controls.view.id, {
      move_visible_property: { property_id: prop.id, before_id: beforeId },
    })
  }
  function toggle(prop: Property, show: boolean) {
    // Shown where it sits in the list, relative to the other shown properties.
    const after = list.slice(list.findIndex((item) => item.id === prop.id) + 1)
    const beforeId = show ? (after.find((item) => shownIds.has(item.id))?.id ?? null) : null
    void actions.updateView(controls.view.id, {
      set_property_visibility: {
        property_id: prop.id,
        visible: show,
        ...(show ? { before_id: beforeId } : {}),
      },
    })
  }
  return (
    <Popover onOpenChange={(open) => open && setOrder(baseOrder)}>
      <PopoverTrigger asChild>
        <Button size="sm" variant="ghost" className={toolClasses}>
          {hiddenCount ? (
            <EyeOff aria-hidden className="size-3.5" />
          ) : (
            <Eye aria-hidden className="size-3.5" />
          )}
          <span className="max-sm:sr-only narrow:max-md:sr-only">{t('toolbar.properties')}</span>
          {hiddenCount ? (
            <span className="tabular-nums">{t('toolbar.hiddenCount', { count: hiddenCount })}</span>
          ) : null}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-1">
        <ul>
          {list.map((prop) => {
            const shown = shownIds.has(prop.id)
            const position = shownInList.indexOf(prop)
            return (
              <li
                key={prop.id}
                className="flex h-(--row-height) items-center gap-2 rounded-md px-2 hover:bg-glass-hover"
              >
                <TypeIcon
                  type={prop.type}
                  className={shown ? 'text-fg-subtle' : 'text-fg-disabled'}
                />
                <span
                  className={cn(
                    'min-w-0 flex-1 truncate text-sm',
                    shown ? 'font-medium' : 'text-fg-muted',
                  )}
                >
                  {prop.name}
                </span>
                {prop.type !== 'title' ? (
                  <>
                    <IconButton
                      size="xs"
                      label={t('property.moveUp')}
                      icon={<ArrowUp aria-hidden className="size-3" />}
                      disabled={!shown || position <= 1}
                      onClick={() => move(prop, shownInList[position - 1]!.id)}
                    />
                    <IconButton
                      size="xs"
                      label={t('property.moveDown')}
                      icon={<ArrowDown aria-hidden className="size-3" />}
                      disabled={!shown || position >= shownInList.length - 1}
                      onClick={() => move(prop, shownInList[position + 2]?.id ?? null)}
                    />
                  </>
                ) : null}
                <Switch
                  aria-label={t('toolbar.showProperty', { name: prop.name })}
                  checked={shown}
                  disabled={prop.type === 'title'}
                  onCheckedChange={(checked) => toggle(prop, checked)}
                />
              </li>
            )
          })}
        </ul>
      </PopoverContent>
    </Popover>
  )
}

function SettingsMenu() {
  const { t } = useTranslation('databases')
  const { database, actions, canEdit: canEditDatabase } = useDatabaseContext()
  const canEdit = useCanEditView()
  const controls = useViewControls()
  const { view, saved } = controls
  const [open, setOpen] = useState(false)
  const [savingRowMode, setSavingRowMode] = useState(false)
  const [coloring, setColoring] = useState(false)
  const [limiting, setLimiting] = useState(false)
  const [nesting, setNesting] = useState(false)
  if (!canEdit) return null
  /** Shows sub-items under their parent, through the relation that says so or a new one. */
  async function nest(on: boolean) {
    if (!on) {
      controls.saveConfig({ nest_by: null })
      return
    }
    const { properties } = database
    // Of the two sides of the relation, the parent is the one that takes one row only.
    const parent = properties.find((prop) => prop.config.single && subItemsOf(prop, properties))
    if (parent) {
      controls.saveConfig({ nest_by: parent.id })
      return
    }
    setNesting(true)
    const made = await actions.addProperty({
      name: uniquePropertyName(t('nesting.parent'), properties),
      type: 'relation',
      config: {
        database_id: database.id,
        two_way: true,
        single: true,
        related_property_name: uniquePropertyName(t('nesting.items'), properties),
      },
    })
    setNesting(false)
    if (made) controls.saveConfig({ nest_by: made.id })
  }
  const dates = database.properties.filter((prop) => DATE_TYPES.has(prop.type))
  const files = database.properties.filter((prop) => prop.type === 'files')
  const places = database.properties.filter((prop) => prop.type === 'place')
  return (
    <>
      {coloring ? <ColorRulesDialog onClose={() => setColoring(false)} /> : null}
      {limiting ? <RowAccessDialog onClose={() => setLimiting(false)} /> : null}
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <IconButton
            size="sm"
            label={t('toolbar.settings')}
            icon={<Settings2 aria-hidden className="size-3.5" />}
            className="text-fg-subtle"
          />
        </PopoverTrigger>
        <PopoverContent
          align="start"
          className="grid max-h-(--radix-popover-content-available-height) w-72 gap-3 overflow-y-auto"
        >
          <div role="group" aria-label={t('settings.layout')}>
            <p className="mb-1.5 text-xs font-semibold text-fg-subtle">{t('settings.layout')}</p>
            <div className="grid grid-cols-3 gap-1">
              {LAYOUTS.filter((layout) => layout !== 'form').map((layout) => {
                const Icon = LAYOUT_ICONS[layout]
                return (
                  <button
                    key={layout}
                    type="button"
                    aria-pressed={view.layout === layout}
                    onClick={() => void actions.updateView(view.id, { layout })}
                    className={cn(
                      'grid h-14 cursor-pointer place-items-center gap-0.5 rounded-sm border text-xs font-medium transition-colors duration-(--duration-fast)',
                      view.layout === layout
                        ? 'border-secondary bg-secondary-soft text-secondary-text'
                        : 'border-glass-divider text-fg-muted hover:bg-glass-hover',
                    )}
                  >
                    <Icon aria-hidden className="size-4" />
                    {t(`layouts.${layout}`)}
                  </button>
                )
              })}
            </div>
          </div>
          <fieldset disabled={savingRowMode} className="border-t border-glass-divider pt-2">
            <legend className="pr-2 text-xs font-semibold text-fg-subtle">
              {t('settings.rowOpen')}
            </legend>
            <div className="grid grid-cols-3 gap-1.5">
              {ROW_OPEN_MODES.map((mode) => (
                <label
                  key={mode}
                  className="group grid cursor-pointer justify-items-center gap-1 rounded-md border border-glass-divider bg-raised px-0.5 py-2 text-center text-xs font-semibold text-fg-muted hover:border-border-control has-checked:border-secondary has-checked:bg-secondary-soft has-checked:text-secondary-text has-focus-visible:outline-2 has-focus-visible:outline-focus"
                >
                  <input
                    type="radio"
                    name={`row-open-${view.id}`}
                    className="sr-only"
                    checked={saved.row_open === mode}
                    onChange={() => {
                      setSavingRowMode(true)
                      setOpen(false)
                      void actions
                        .updateView(view.id, { config: { row_open: mode } })
                        .finally(() => {
                          setSavingRowMode(false)
                        })
                    }}
                  />
                  <RowOpenIcon mode={mode} />
                  {t(`settings.rowMode.${mode}`)}
                </label>
              ))}
            </div>
            <p className="mt-1.5 text-xs text-fg-subtle">{t('settings.rowOpenNote')}</p>
          </fieldset>
          {database.templates.length > 0 ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">
                {t('settings.defaultTemplate')}
              </span>
              <Select
                value={
                  database.templates.find((template) => template.id === saved.default_template)
                    ?.id ?? ''
                }
                onChange={(event) =>
                  void actions.updateView(view.id, {
                    config: { default_template: event.target.value || null },
                  })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                <option value="">{t('settings.emptyRow')}</option>
                {database.templates.map((template) => (
                  <option key={template.id} value={template.id}>
                    {template.name}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {/* Task settings belong to the database, not to the view shown. */}
          {canEditDatabase ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">{t('pageLayout.title')}</span>
              <Select
                value={database.page_layout_set ? database.page_layout : 'default'}
                onChange={(event) =>
                  void actions.update({
                    page_layout:
                      event.target.value === 'default'
                        ? null
                        : (event.target.value as Database['page_layout']),
                  })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                <option value="default">
                  {t('pageLayout.default', {
                    value: t(`pageLayout.${database.page_layout_default?.value ?? 'stacked'}`),
                  })}
                </option>
                {rowPageLayouts.map((layout) => (
                  <option key={layout} value={layout}>
                    {t(`pageLayout.${layout}`)}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {isAdminRole(database.role) ? (
            <Button
              size="sm"
              variant="ghost"
              className="justify-start"
              onClick={() => {
                setOpen(false)
                setLimiting(true)
              }}
            >
              <Lock aria-hidden className="size-3.5" />
              {t('rowAccess.title')}
              <span className="text-xs text-fg-subtle">
                {t(database.restricted_by ? 'rowAccess.someShort' : 'rowAccess.everyoneShort')}
              </span>
            </Button>
          ) : null}
          {canEditDatabase ? <TaskSettings /> : null}
          {view.layout === 'calendar' || view.layout === 'timeline' ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">
                {t('settings.dateProperty')}
              </span>
              <Select
                value={saved.date_property ?? ''}
                onChange={(event) =>
                  controls.saveConfig({ date_property: event.target.value || null })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                <option value="">{t('settings.chooseDate')}</option>
                {dates.map((prop) => (
                  <option key={prop.id} value={prop.id}>
                    {prop.name}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {view.layout === 'map' && places.length > 1 ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">
                {t('settings.placeProperty')}
              </span>
              <Select
                value={saved.place_property ?? places[0]!.id}
                onChange={(event) => controls.saveConfig({ place_property: event.target.value })}
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                {places.map((prop) => (
                  <option key={prop.id} value={prop.id}>
                    {prop.name}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {view.layout === 'gallery' ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">{t('settings.cover')}</span>
              <Select
                value={saved.cover ?? ''}
                onChange={(event) => controls.saveConfig({ cover: event.target.value || null })}
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                <option value="">{t('settings.noCover')}</option>
                <option value={PAGE_COVER}>{t('settings.pageCover')}</option>
                {files.map((prop) => (
                  <option key={prop.id} value={prop.id}>
                    {prop.name}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {view.layout === 'gallery' || view.layout === 'board' ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">{t('settings.cardSize')}</span>
              <Select
                value={saved.card_size}
                onChange={(event) =>
                  controls.saveConfig({
                    card_size: event.target.value as 'small' | 'medium' | 'large',
                  })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                {(['small', 'medium', 'large'] as const).map((size) => (
                  <option key={size} value={size}>
                    {t(`settings.size.${size}`)}
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
          {view.layout === 'table' || view.layout === 'list' ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">
                {t('settings.rowsShown')}
              </span>
              <Select
                value={saved.row_limit ?? ''}
                onChange={(event) =>
                  controls.saveConfig({
                    row_limit:
                      ROW_LIMITS.find((limit) => String(limit) === event.target.value) ?? null,
                  })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                {ROW_LIMITS.map((limit) => (
                  <option key={limit} value={limit}>
                    {limit}
                  </option>
                ))}
                <option value="">{t('settings.allRows')}</option>
              </Select>
            </label>
          ) : null}
          {view.layout === 'board' ? (
            <label className="grid gap-1 text-sm">
              <span className="text-xs font-semibold text-fg-subtle">{t('settings.lanes')}</span>
              <Select
                value={saved.subgroup_by ?? ''}
                onChange={(event) =>
                  controls.saveConfig({ subgroup_by: event.target.value || null })
                }
                className="[&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                <option value="">{t('settings.noLanes')}</option>
                {database.properties
                  .filter((prop) => GROUPABLE_TYPES.has(prop.type) && prop.id !== saved.group_by)
                  .map((prop) => (
                    <option key={prop.id} value={prop.id}>
                      {prop.name}
                    </option>
                  ))}
              </Select>
            </label>
          ) : null}
          {view.layout === 'table' ? (
            <Switch
              checked={Boolean(saved.nest_by)}
              disabled={nesting}
              onCheckedChange={(on) => void nest(on)}
              label={t('nesting.title')}
              className="text-sm"
            />
          ) : null}
          {view.layout === 'table' ? (
            <Switch
              checked={saved.wrap_cells}
              onCheckedChange={(wrap_cells) => controls.saveConfig({ wrap_cells })}
              label={t('settings.wrap')}
              className="text-sm"
            />
          ) : null}
          {view.layout === 'board' || controls.spec.group_by ? (
            <>
              <Switch
                checked={saved.hide_empty_groups}
                onCheckedChange={(hide_empty_groups) => controls.saveConfig({ hide_empty_groups })}
                label={t('settings.hideEmpty')}
                className="text-sm"
              />
              <Switch
                checked={saved.show_empty_no_value}
                onCheckedChange={(show_empty_no_value) =>
                  controls.saveConfig({ show_empty_no_value })
                }
                label={t('settings.showEmptyNoValue')}
                className="text-sm"
              />
            </>
          ) : null}
          {view.layout === 'table' ||
          view.layout === 'list' ||
          view.layout === 'board' ||
          view.layout === 'gallery' ? (
            <Button
              size="sm"
              variant="ghost"
              className="justify-start"
              onClick={() => {
                setOpen(false)
                setColoring(true)
              }}
            >
              <PaintBucket aria-hidden className="size-3.5" />
              {t('coloring.title')}
              {saved.colors.length ? (
                <span className="text-xs text-fg-subtle">{saved.colors.length}</span>
              ) : null}
            </Button>
          ) : null}
        </PopoverContent>
      </Popover>
    </>
  )
}

function RowOpenIcon({ mode }: { mode: RowOpenMode }) {
  return (
    <svg aria-hidden viewBox="0 0 44 30" className="h-7.5 w-11">
      <rect x="1" y="1" width="42" height="28" rx="3.5" className="fill-surface stroke-current" />
      {mode !== 'full' ? (
        <path
          d={mode === 'side' ? 'M6 8h14M6 13h14M6 18h10' : 'M6 8h32M6 22h32'}
          strokeLinecap="round"
          className="stroke-current opacity-35"
        />
      ) : null}
      <rect
        x={mode === 'side' ? 26 : mode === 'center' ? 11 : 4}
        y={mode === 'center' ? 5 : 4}
        width={mode === 'side' ? 14 : mode === 'center' ? 22 : 36}
        height={mode === 'center' ? 20 : 22}
        rx="2"
        className="fill-current opacity-25 group-has-checked:opacity-40"
      />
    </svg>
  )
}
