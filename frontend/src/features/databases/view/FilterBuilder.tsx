import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ListPlus, Plus, Trash2, TriangleAlert } from 'lucide-react'
import { createContext, useContext, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { Button, IconButton } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { memberLabel } from '@/features/people/rules'
import { pageKeys } from '@/features/pages/api'
import { dateLabel } from '@/features/pages/editor/typedDates'
import { cn } from '@/lib/cn'
import { databaseKeys, linkablePages, linkablePagesById, queryPickerRows } from '../api'
import { InvitedOptions } from '../components/InvitedOptions'
import { useDatabaseContext } from '../context'
import { useMentionChoices } from '../mentions'
import {
  MENTION_ME,
  asRootGroup,
  defaultLeaf,
  fromRootGroup,
  isGroup,
  isRecordId,
  leafFits,
  listsRelated,
  makeGroup,
  OPERATORS,
  PERIODS,
  RELATIVE_DATES,
  daySpan,
  THIS_PAGE,
  valueKind,
  withOperator,
} from '../model/filters'
import { optionsOf } from '../model/types'
import type { FilterLeaf, FilterNode, Property } from '../model/types'
import { parseNumber } from '../model/values'

const fieldClasses = '[&_select]:h-(--control-sm) [&_select]:text-sm'
const inputClasses =
  'h-(--control-sm) w-full min-w-0 rounded-sm border border-border-control bg-surface px-2 text-sm caret-accent outline-none focus-visible:border-focus focus-visible:shadow-[inset_0_0_0_0.5px_var(--color-focus),0_0_0_3px_var(--color-focus-soft)]'

/** Whether relation conditions can name the page the filter is shown in. */
const ThisPageContext = createContext(false)

/**
 * Conditions that read as a sentence: "Where Status is Done, and Due is
 * before today". Each group has its own and / or.
 */
export function FilterBuilder({
  filter,
  onChange,
  allowedProperties,
  thisPage = false,
}: {
  allowedProperties?: Property[]
  /** The filter of a view, which can be shown in pages. */
  thisPage?: boolean
  filter: FilterNode | null
  onChange: (filter: FilterNode | null) => void
}) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const root = asRootGroup(filter)
  const properties = (allowedProperties ?? database.properties).filter(
    (prop) => OPERATORS[prop.type].length,
  )
  return (
    <div className="grid gap-2" role="group" aria-label={t('filter.title')}>
      {root.children.length === 0 ? (
        <p className="px-1 text-sm text-fg-subtle">{t('filter.empty')}</p>
      ) : null}
      <ThisPageContext.Provider value={thisPage}>
        <GroupEditor {...root} properties={properties} depth={1} onChange={onChange} />
      </ThisPageContext.Provider>
    </div>
  )
}

function GroupEditor({
  children,
  join,
  properties,
  depth,
  onChange,
}: {
  children: FilterNode[]
  join: 'and' | 'or'
  properties: Property[]
  depth: number
  onChange: (node: FilterNode | null) => void
}) {
  const { t } = useTranslation('databases')
  const first = properties[0]
  const replace = (index: number, next: FilterNode | null) => {
    const updated = [...children]
    updated.splice(index, 1, ...(next ? [next] : []))
    onChange(fromRootGroup(join, updated))
  }
  return (
    <>
      <ol className="grid gap-1.5">
        {children.map((child, index) => (
          <li key={index} className="grid gap-2 sm:grid-cols-[4.5rem_minmax(0,1fr)] sm:items-start">
            <Joiner
              index={index}
              join={join}
              onJoin={(next) => onChange(makeGroup(next, children))}
            />
            {isGroup(child) ? (
              <div className="min-w-0 grid gap-1.5 rounded-md border border-glass-divider bg-glass-hover p-2">
                <GroupEditor
                  {...asRootGroup(child)}
                  properties={properties}
                  depth={depth + 1}
                  onChange={(next) => replace(index, next)}
                />
              </div>
            ) : (
              <Condition
                leaf={child}
                properties={properties}
                onChange={(next) => replace(index, next)}
                onRemove={() => replace(index, null)}
              />
            )}
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-1">
        <Button
          size="sm"
          variant="ghost"
          disabled={!first}
          onClick={() => first && onChange(makeGroup(join, [...children, defaultLeaf(first)]))}
        >
          <Plus aria-hidden className="size-3.5" />
          {t('filter.addCondition')}
        </Button>
        {depth < 3 ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={!first}
            onClick={() =>
              first &&
              onChange(
                makeGroup(join, [
                  ...children,
                  makeGroup(join === 'and' ? 'or' : 'and', [defaultLeaf(first)]),
                ]),
              )
            }
          >
            <ListPlus aria-hidden className="size-3.5" />
            {t('filter.addGroup')}
          </Button>
        ) : null}
        {depth === 1 && children.length ? (
          <Button size="sm" variant="ghost" className="ml-auto" onClick={() => onChange(null)}>
            {t('filter.clear')}
          </Button>
        ) : null}
      </div>
    </>
  )
}

function Joiner({
  index,
  join,
  onJoin,
}: {
  index: number
  join: 'and' | 'or'
  onJoin: (join: 'and' | 'or') => void
}) {
  const { t } = useTranslation('databases')
  if (index === 0)
    return <span className="pt-1 pl-1 text-sm text-fg-subtle">{t('filter.where')}</span>
  if (index > 1)
    return <span className="pt-1 pl-1 text-sm text-fg-subtle">{t(`filter.${join}`)}</span>
  return (
    <Select
      aria-label={t('filter.join')}
      value={join}
      onChange={(event) => onJoin(event.target.value as 'and' | 'or')}
      className={fieldClasses}
    >
      <option value="and">{t('filter.and')}</option>
      <option value="or">{t('filter.or')}</option>
    </Select>
  )
}

export function Condition({
  leaf,
  properties,
  operatorsOf = (prop) => OPERATORS[prop.type],
  onChange,
  onRemove,
}: {
  leaf: FilterLeaf
  properties: Property[]
  /** The conditions offered for a property: all that fit its type unless told otherwise. */
  operatorsOf?: (prop: Property) => readonly string[]
  onChange: (leaf: FilterLeaf) => void
  onRemove: () => void
}) {
  const { t } = useTranslation('databases')
  const prop = properties.find((item) => item.id === leaf.property)
  const fits = leafFits(prop, leaf)
  if (!prop) {
    return (
      <div className="flex items-center gap-2 rounded-sm bg-warning-soft px-2 py-1 text-sm text-warning-text">
        <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
        {t('filter.deletedProperty')}
        <IconButton
          size="sm"
          label={t('filter.remove')}
          icon={<Trash2 aria-hidden className="size-3.5" />}
          onClick={onRemove}
        />
      </div>
    )
  }
  return (
    <div className={cn('grid gap-1', !fits && 'rounded-sm bg-warning-soft p-1.5')}>
      {!fits ? (
        <p className="flex items-center gap-1.5 text-xs font-medium text-warning-text">
          <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
          {t(leaf.needs_repair ? 'filter.repairCondition' : 'filter.misfit')}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-1.5">
        <Select
          aria-label={t('filter.property')}
          value={prop.id}
          onChange={(event) => {
            const next = properties.find((item) => item.id === event.target.value)
            if (next) onChange(defaultLeaf(next))
          }}
          className={cn(fieldClasses, 'w-36 shrink-0')}
        >
          {properties.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('filter.operator')}
          value={leaf.needs_repair ? '' : leaf.operator}
          onChange={(event) => onChange(withOperator(prop, leaf, event.target.value))}
          className={cn(fieldClasses, 'w-40 shrink-0')}
        >
          {leaf.needs_repair || !OPERATORS[prop.type].includes(leaf.operator) ? (
            <option value={leaf.needs_repair ? '' : leaf.operator} disabled>
              {t('filter.chooseOperator')}
            </option>
          ) : null}
          {operatorsOf(prop).map((operator) => (
            <option key={operator} value={operator}>
              {prop.type === 'sub_pages' && operator === 'is_not_empty'
                ? t('subpages.hasPages')
                : t(`operators.${operator}` as 'operators.equals')}
            </option>
          ))}
        </Select>
        <div className="min-w-32 flex-1">
          {!leaf.needs_repair && OPERATORS[prop.type].includes(leaf.operator) ? (
            <ValueField
              prop={prop}
              leaf={leaf}
              onChange={(value) =>
                onChange({ property: leaf.property, operator: leaf.operator, value })
              }
            />
          ) : null}
        </div>
        <IconButton
          size="sm"
          label={t('filter.remove')}
          icon={<Trash2 aria-hidden className="size-3.5" />}
          onClick={onRemove}
        />
      </div>
    </div>
  )
}

function DateValue({
  value,
  onChange,
  label,
}: {
  value: unknown
  onChange: (value: string) => void
  label: string
}) {
  const { t } = useTranslation('databases')
  const text = typeof value === 'string' ? value : 'today'
  const relative = (RELATIVE_DATES as readonly string[]).includes(text)
  return (
    <div className="flex gap-1.5">
      <Select
        aria-label={label}
        value={relative ? text : 'exact'}
        onChange={(event) =>
          onChange(
            event.target.value === 'exact'
              ? new Date().toISOString().slice(0, 10)
              : event.target.value,
          )
        }
        className={cn(fieldClasses, relative ? 'w-full' : 'w-32 shrink-0')}
      >
        {RELATIVE_DATES.map((day) => (
          <option key={day} value={day}>
            {t(`relative.${day}`)}
          </option>
        ))}
        <option value="exact">{t('relative.exact')}</option>
      </Select>
      {!relative ? (
        <input
          type="date"
          aria-label={t('filter.exactDate')}
          value={text}
          onChange={(event) => event.target.value && onChange(event.target.value)}
          className={inputClasses}
        />
      ) : null}
    </div>
  )
}

/** A week, a month or a year around today, or a number of days before or after it. */
function PeriodValue({ value, onChange }: { value: unknown; onChange: (value: string) => void }) {
  const { t } = useTranslation('databases')
  const span = daySpan(value)
  return (
    <div className="flex gap-1.5">
      <Select
        aria-label={t('filter.value')}
        value={span ? span.side : String(value ?? 'this_week')}
        onChange={(event) => {
          const next = event.target.value
          onChange(next === 'past' || next === 'next' ? `${next}_${span?.days ?? 7}_days` : next)
        }}
        className={cn(fieldClasses, span ? 'w-36 shrink-0' : 'w-full')}
      >
        {PERIODS.map((period) => (
          <option key={period} value={period}>
            {t(`periods.${period}`)}
          </option>
        ))}
        <option value="past">{t('periods.past')}</option>
        <option value="next">{t('periods.next')}</option>
      </Select>
      {span ? (
        <input
          type="number"
          min={1}
          max={9999}
          aria-label={t('periods.days')}
          value={span.days}
          onChange={(event) => {
            const days = Math.trunc(Number(event.target.value))
            if (days >= 1 && days <= 9999) onChange(`${span.side}_${days}_days`)
          }}
          className={inputClasses}
        />
      ) : null}
    </div>
  )
}

function ValueField({
  prop,
  leaf,
  onChange,
}: {
  prop: Property
  leaf: FilterLeaf
  onChange: (value: unknown) => void
}) {
  const { t, i18n } = useTranslation('databases')
  const { members, me } = useDatabaseContext()
  const thisPage = useContext(ThisPageContext)
  const kind = valueKind(prop.type, leaf.operator)
  const value = leaf.value
  switch (kind) {
    case 'none':
      return null
    case 'text':
      return (
        <input
          aria-label={t('filter.value')}
          value={typeof value === 'string' ? value : ''}
          placeholder={t('filter.valuePlaceholder')}
          onChange={(event) => onChange(event.target.value)}
          className={inputClasses}
        />
      )
    case 'number':
    case 'any':
      if (thisPage && listsRelated(prop)) {
        return <ListedValue value={value} onChange={onChange} />
      }
      return (
        <input
          aria-label={t('filter.value')}
          defaultValue={value === undefined || value === null ? '' : String(value)}
          inputMode={kind === 'number' ? 'decimal' : undefined}
          placeholder={t('filter.valuePlaceholder')}
          onChange={(event) => {
            const text = event.target.value
            const number = parseNumber(text, i18n.language)
            if (kind === 'number') onChange(number ?? undefined)
            else onChange(number ?? (text === 'true' ? true : text === 'false' ? false : text))
          }}
          className={inputClasses}
        />
      )
    case 'option':
      return (
        <Select
          aria-label={t('filter.value')}
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value || undefined)}
          className={fieldClasses}
        >
          <option value="">{t('filter.chooseOption')}</option>
          {optionsOf(prop).map((option) => (
            <option key={option.id} value={option.id}>
              {option.name}
            </option>
          ))}
        </Select>
      )
    case 'options': {
      const chosen = Array.isArray(value) ? value.map(String) : []
      return (
        <div className="flex flex-wrap gap-1" role="group" aria-label={t('filter.value')}>
          {optionsOf(prop).map((option) => {
            const on = chosen.includes(option.id)
            return (
              <button
                key={option.id}
                type="button"
                aria-pressed={on}
                onClick={() =>
                  onChange(on ? chosen.filter((id) => id !== option.id) : [...chosen, option.id])
                }
                className={cn(
                  'h-6 cursor-pointer rounded-xs border px-1.5 text-xs font-medium transition-colors duration-(--duration-fast)',
                  on
                    ? 'border-transparent bg-secondary-soft text-secondary-text'
                    : 'border-glass-divider text-fg-muted hover:bg-glass-hover',
                )}
              >
                {option.name}
              </button>
            )
          })}
        </div>
      )
    }
    case 'person':
      return (
        <Select
          aria-label={t('filter.value')}
          value={typeof value === 'string' ? value : 'me'}
          onChange={(event) => onChange(event.target.value)}
          className={fieldClasses}
        >
          <option value="me">{t('filter.me')}</option>
          {members
            .filter((member) => member.user_id !== me.id)
            .map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {memberLabel(member, members)}
              </option>
            ))}
          <InvitedOptions held={value} />
        </Select>
      )
    case 'relation':
      return <RelationValue prop={prop} value={value} onChange={onChange} />
    case 'page':
      return <PageValue value={value} onChange={onChange} />
    case 'mention':
      return <MentionFilter value={value} onChange={onChange} />
    case 'checkbox':
      return (
        <Select
          aria-label={t('filter.value')}
          value={value === false ? 'false' : 'true'}
          onChange={(event) => onChange(event.target.value === 'true')}
          className={fieldClasses}
        >
          <option value="true">{t('filter.checked')}</option>
          <option value="false">{t('filter.unchecked')}</option>
        </Select>
      )
    case 'date':
      return <DateValue label={t('filter.value')} value={value} onChange={onChange} />
    case 'period':
      return <PeriodValue value={value} onChange={onChange} />
    case 'dateRange': {
      const [from, to] = Array.isArray(value) ? value : ['today', 'today']
      return (
        <div className="grid gap-1.5">
          <DateValue
            label={t('filter.from')}
            value={from}
            onChange={(next) => onChange([next, to])}
          />
          <DateValue
            label={t('filter.to')}
            value={to}
            onChange={(next) => onChange([from, next])}
          />
        </div>
      )
    }
    default:
      return null
  }
}

/** A value listed from the related rows: some text, or the page the view is shown in. */
function ListedValue({ value, onChange }: { value: unknown; onChange: (value: unknown) => void }) {
  const { t } = useTranslation('databases')
  const here = value === THIS_PAGE
  return (
    <div className="flex gap-1.5">
      <Select
        aria-label={t('filter.valueKind')}
        value={here ? THIS_PAGE : 'text'}
        onChange={(event) => onChange(event.target.value === THIS_PAGE ? THIS_PAGE : undefined)}
        className={cn(fieldClasses, here ? 'w-full' : 'w-32 shrink-0')}
      >
        <option value="text">{t('filter.text')}</option>
        <option value={THIS_PAGE}>{t('filter.thisPage')}</option>
      </Select>
      {here ? null : (
        <input
          aria-label={t('filter.value')}
          value={value === undefined || value === null ? '' : String(value)}
          placeholder={t('filter.valuePlaceholder')}
          onChange={(event) => onChange(event.target.value)}
          className={inputClasses}
        />
      )}
    </div>
  )
}

function RelationValue({
  prop,
  value,
  onChange,
}: {
  prop: Property
  value: unknown
  onChange: (value: unknown) => void
}) {
  const { t } = useTranslation('databases')
  const thisPage = useContext(ThisPageContext)
  const target = (prop.config as { database_id?: string }).database_id ?? ''
  const client = useQueryClient()
  const rows = useQuery({
    queryKey: databaseKeys.picker(target, ''),
    queryFn: ({ signal }) => queryPickerRows(client, target, { limit: 100 }, signal),
    enabled: Boolean(target),
    staleTime: 30_000,
  })
  return (
    <Select
      aria-label={t('filter.value')}
      value={typeof value === 'string' ? value : ''}
      onChange={(event) => onChange(event.target.value || undefined)}
      className={fieldClasses}
    >
      <option value="">{t('filter.chooseRow')}</option>
      {thisPage || value === THIS_PAGE ? (
        <option value={THIS_PAGE}>{t('filter.thisPage')}</option>
      ) : null}
      {(rows.data?.rows ?? []).map((row) => (
        <option key={row.id} value={row.id}>
          {row.title || t('untitled')}
        </option>
      ))}
    </Select>
  )
}

/** A person, a day, or a page, a row or a database, found by what is typed. */
function MentionFilter({
  value,
  onChange,
}: {
  value: unknown
  onChange: (value: unknown) => void
}) {
  const { t, i18n } = useTranslation('databases')
  const { members } = useDatabaseContext()
  const chosen = typeof value === 'string' ? value : ''
  const [search, setSearch] = useState('')
  const { days, people, pages } = useMentionChoices(search)
  const named = useQuery({
    queryKey: pageKeys.page(chosen),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: chosen } }, signal })),
    enabled: isRecordId(chosen),
    staleTime: 30_000,
    retry: false,
  })
  const groups = [
    { label: t('mention.days'), items: days },
    { label: t('mention.people'), items: people },
    { label: t('mention.pages'), items: pages },
  ]
  const listed = groups.some((group) => group.items.some((item) => item.id === chosen))
  // What was chosen keeps its place while something else is searched.
  const current = chosen.startsWith('@')
    ? members.find((member) => `@${member.user_id}` === chosen)?.name
    : isRecordId(chosen)
      ? named.data && (named.data.title || t('untitled'))
      : dateLabel(chosen, i18n.language)
  return (
    <div className="grid gap-1.5">
      <input
        type="search"
        aria-label={t('mention.search')}
        placeholder={t('mention.search')}
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        className={inputClasses}
      />
      <Select
        aria-label={t('filter.value')}
        value={chosen}
        onChange={(event) => onChange(event.target.value || undefined)}
        className={fieldClasses}
      >
        <option value="">{t('mention.choose')}</option>
        <option value={MENTION_ME}>{t('filter.me')}</option>
        {chosen && chosen !== MENTION_ME && !listed ? (
          <option value={chosen}>
            {current ?? (named.isFetching ? t('rows.loading') : t('filter.restrictedPage'))}
          </option>
        ) : null}
        {groups.map((group) =>
          group.items.length ? (
            <optgroup key={group.label} label={group.label}>
              {group.items.map((item) => (
                <option key={item.id} value={item.id}>
                  {[item.title || t('untitled'), item.hint].filter(Boolean).join(' · ')}
                </option>
              ))}
            </optgroup>
          ) : null,
        )}
      </Select>
    </div>
  )
}

/** Pages of the project found by title, with the one chosen read apart by its id. */
function PageValue({ value, onChange }: { value: unknown; onChange: (value: unknown) => void }) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const chosen = typeof value === 'string' ? value : ''
  const [search, setSearch] = useState('')
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(search.trim()), 150)
    return () => clearTimeout(timer)
  }, [search])
  const pages = useQuery({
    queryKey: databaseKeys.pagePicker(database.id, debounced),
    queryFn: ({ signal }) => linkablePages(database.id, debounced, signal),
    staleTime: 30_000,
    placeholderData: (previous) => previous,
  })
  const current = useQuery({
    queryKey: databaseKeys.pageChoice(database.id, chosen),
    queryFn: ({ signal }) => linkablePagesById(database.id, [chosen], signal),
    enabled: isRecordId(chosen),
    staleTime: 30_000,
  })
  const found = pages.data ?? []
  const picked = current.data?.find((page) => page.id === chosen)
  const options =
    picked && !found.some((page) => page.id === picked.id) ? [picked, ...found] : found
  // A page the reader cannot read, or no longer a page of the project, keeps its place.
  const unreadable = chosen && !options.some((page) => page.id === chosen)
  return (
    <div className="grid gap-1.5">
      <input
        type="search"
        aria-label={t('filter.searchPages')}
        placeholder={t('filter.searchPages')}
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        className={inputClasses}
      />
      <Select
        aria-label={t('filter.value')}
        value={chosen}
        onChange={(event) => onChange(event.target.value || undefined)}
        className={fieldClasses}
      >
        <option value="">{t('filter.choosePage')}</option>
        {unreadable ? (
          <option value={chosen}>
            {current.isFetching ? t('rows.loading') : t('filter.restrictedPage')}
          </option>
        ) : null}
        {options.map((page) => (
          <option key={page.id} value={page.id}>
            {page.title || t('untitled')}
          </option>
        ))}
      </Select>
    </div>
  )
}
