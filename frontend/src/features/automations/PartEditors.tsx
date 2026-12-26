/*
 * The small editors behind each part of the sentence: what starts the rule,
 * which items it looks at, and what it does.
 */
import { useQuery } from '@tanstack/react-query'
import {
  Bell,
  CalendarClock,
  FileText,
  Hand,
  Hash,
  Lightbulb,
  ListChecks,
  Newspaper,
  Plug,
  Plus,
  Tags,
  TextQuote,
  Webhook,
  X,
  Zap,
} from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { isAdminRole, useLevels, useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { LevelTag, levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox, Switch } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { iconXs } from '@/components/ui/icon'
import { Input, Select, Textarea } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { SOURCE_FILTERS } from '@/features/memories/describe'
import { useSourceName } from '@/features/memories/marks'
import { useMembers } from '@/features/people/api'
import { hasCapability, sourceKeys, useConnections } from '@/features/sources/api'
import { cn } from '@/lib/cn'
import type { Action, ActionType, BlockShape, Conditions, Trigger, TriggerType } from './api'
import { ADMIN_ACTIONS, EVENT_ONLY_ACTIONS, isItemAction } from './api'
import { BLOCK_SHAPE_KEYS } from './living/shapes'
import { choicesOf } from './choices'
import type { Draft } from './draft'
import { EDITABLE_ACTIONS, defaultAction, defaultTrigger } from './draft'
import { ChannelPicker, PagePicker, usePostableChannels } from './pickers'
import { formatRun, nextRuns } from './schedule'
import { scheduleText } from './sentence'
import { CONTENT_FIELDS, WEBHOOK_FIELDS, useWebhookReach, useWebhooks } from './webhooks'

export interface PartEditorProps {
  draft: Draft
  onChange: (draft: Draft) => void
  workspace: Workspace
}

/** A titled block inside a part editor. */
function Block({
  title,
  help,
  children,
}: {
  title: ReactNode
  help?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="grid gap-2">
      <div>
        <h4 className="text-sm font-semibold">{title}</h4>
        {help ? <p className="text-xs leading-snug text-fg-subtle">{help}</p> : null}
      </div>
      {children}
    </div>
  )
}

/** A choice among a few, as compact rows with an icon and a line of help. */
function OptionList<T extends string>({
  label,
  value,
  options,
  onChange,
  compact = false,
}: {
  label: string
  value: T
  options: { value: T; label: string; help?: string; icon: ReactNode; disabled?: boolean }[]
  onChange: (value: T) => void
  /** Two columns, help on hover: for longer lists. */
  compact?: boolean
}) {
  const name = useId()
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={cn('grid gap-1', compact && 'grid-cols-2')}
    >
      {options.map((option) => (
        <label
          key={option.value}
          title={compact ? option.help : undefined}
          className={cn(
            'flex cursor-pointer items-start gap-2.5 rounded-sm border border-transparent px-2 py-1.5',
            'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
            'has-checked:border-secondary has-checked:bg-secondary-soft',
            'has-disabled:cursor-not-allowed has-disabled:opacity-60 has-disabled:hover:bg-transparent',
            'has-focus-visible:outline-2 has-focus-visible:outline-focus',
          )}
        >
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === option.value}
            disabled={option.disabled}
            onChange={() => onChange(option.value)}
            className="sr-only"
          />
          <span className="mt-0.5 text-fg-subtle [&>svg]:size-4">{option.icon}</span>
          <span className="grid gap-0.5 leading-snug">
            <span className="text-sm font-medium text-fg">{option.label}</span>
            {option.help && !compact ? (
              <span className="text-xs text-fg-muted">{option.help}</span>
            ) : null}
          </span>
        </label>
      ))}
    </div>
  )
}

// --- Trigger --------------------------------------------------------------------

const DEBOUNCES = [0, 30, 60, 300, 900] as const
const INTERVALS = [15, 30, 60, 120, 360, 720, 1440] as const
const WEEKDAYS = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
] as const

export function TriggerEditor({
  draft,
  onChange,
  workspace,
  timeZone,
}: PartEditorProps & { timeZone: string }) {
  const { t } = useTranslation('automations')
  const trigger = draft.trigger
  const living = draft.action.type === 'living_block'
  const eventOnly = EVENT_ONLY_ACTIONS.includes(draft.action.type)
  const setTrigger = (next: Trigger) => onChange({ ...draft, trigger: next })
  if (draft.action.type === 'database_action' && trigger.type === 'property_changed')
    return <p>{t('database.propertyChanged')}</p>
  const types: {
    value: Extract<TriggerType, 'memory_item' | 'page' | 'schedule' | 'manual'>
    icon: ReactNode
    disabled?: boolean
  }[] = [
    { value: 'memory_item', icon: <Zap aria-hidden /> },
    { value: 'page', icon: <FileText aria-hidden />, disabled: living },
    { value: 'schedule', icon: <CalendarClock aria-hidden />, disabled: eventOnly },
    { value: 'manual', icon: <Hand aria-hidden />, disabled: eventOnly },
  ]
  return (
    <div className="grid gap-4">
      <OptionList
        label={t('editor.trigger.label')}
        value={trigger.type}
        onChange={(type) => {
          if (type === 'memory_item' || type === 'page' || type === 'schedule' || type === 'manual')
            setTrigger(defaultTrigger(type))
        }}
        options={types.map((type) => ({
          ...type,
          label: t(`editor.trigger.types.${type.value}`),
          help: type.disabled
            ? t('editor.trigger.notWithAction')
            : t(`editor.trigger.typesHelp.${type.value}`),
        }))}
      />
      {trigger.type === 'memory_item' ? (
        <MemoryTriggerFields draft={draft} onChange={onChange} workspace={workspace} />
      ) : null}
      {trigger.type === 'page' ? (
        <Block title={t('editor.trigger.whichPage')}>
          <PagePicker
            workspace={workspace}
            projectId={draft.project_id}
            value={trigger.page_id}
            onChange={(pageId) => setTrigger({ ...trigger, page_id: pageId })}
            anyLabel={t('editor.trigger.anyPage')}
          />
          <DebounceField
            value={trigger.debounce_seconds}
            options={[10, 60, 120, 600, 3600]}
            onChange={(debounce_seconds) => setTrigger({ ...trigger, debounce_seconds })}
          />
        </Block>
      ) : null}
      {trigger.type === 'schedule' ? (
        <ScheduleFields trigger={trigger} onChange={setTrigger} timeZone={timeZone} />
      ) : null}
      {trigger.type === 'manual' ? (
        <p className="rounded-sm bg-subtle px-3 py-2 text-xs leading-snug text-fg-muted">
          {isItemAction(draft.action.type)
            ? t('editor.trigger.manualItems')
            : t('editor.trigger.manualPage')}
        </p>
      ) : null}
    </div>
  )
}

function MemoryTriggerFields({ draft, onChange }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const trigger = draft.trigger as Extract<Trigger, { type: 'memory_item' }>
  const kinds = draft.conditions.kinds
  const imported = draft.conditions.exclude_source_types.includes('manual')
  const setEvents = (event: 'created' | 'updated', on: boolean) => {
    const events = on
      ? [...new Set([...trigger.events, event])]
      : trigger.events.filter((item) => item !== event)
    if (events.length === 0) return
    onChange({ ...draft, trigger: { ...trigger, events } })
  }
  const setKind = (kind: Conditions['kinds'][number], on: boolean) => {
    const next = on ? [...new Set([...kinds, kind])] : kinds.filter((item) => item !== kind)
    const conditions = { ...draft.conditions, kinds: next }
    if (!next.includes('source') && next.length) {
      conditions.exclude_source_types = conditions.exclude_source_types.filter(
        (type) => type !== 'manual',
      )
    }
    onChange({ ...draft, conditions })
  }
  const setImported = (on: boolean) =>
    onChange({
      ...draft,
      conditions: {
        ...draft.conditions,
        exclude_source_types: on
          ? [...new Set([...draft.conditions.exclude_source_types, 'manual'])]
          : draft.conditions.exclude_source_types.filter((type) => type !== 'manual'),
      },
    })
  return (
    <>
      <Block title={t('editor.trigger.when')}>
        <div className="flex flex-wrap gap-x-5 gap-y-2">
          <Checkbox
            label={t('editor.trigger.created')}
            checked={trigger.events.includes('created')}
            onCheckedChange={(checked) => setEvents('created', checked === true)}
          />
          <Checkbox
            label={t('editor.trigger.updated')}
            checked={trigger.events.includes('updated')}
            onCheckedChange={(checked) => setEvents('updated', checked === true)}
          />
        </div>
      </Block>
      <Block title={t('editor.trigger.what')} help={t('editor.trigger.whatHelp')}>
        <div className="flex flex-wrap gap-x-5 gap-y-2">
          {(['source', 'fact', 'page'] as const).map((kind) => (
            <Checkbox
              key={kind}
              label={t(`editor.kinds.${kind}`)}
              checked={kinds.includes(kind)}
              onCheckedChange={(checked) => setKind(kind, checked === true)}
            />
          ))}
        </div>
        {kinds.length === 0 || kinds.includes('source') ? (
          <Switch
            label={<span className="text-sm">{t('editor.trigger.onlyImported')}</span>}
            checked={imported}
            onCheckedChange={setImported}
          />
        ) : null}
      </Block>
      <DebounceField
        value={trigger.debounce_seconds}
        options={DEBOUNCES}
        onChange={(debounce_seconds) =>
          onChange({ ...draft, trigger: { ...trigger, debounce_seconds } })
        }
      />
    </>
  )
}

function DebounceField({
  value,
  options,
  onChange,
}: {
  value: number
  options: readonly number[]
  onChange: (value: number) => void
}) {
  const { t } = useTranslation('automations')
  const all = options.includes(value) ? options : [...options, value].sort((a, b) => a - b)
  return (
    <FormField label={t('editor.trigger.debounce')} help={t('editor.trigger.debounceHelp')}>
      <Select value={value} onChange={(event) => onChange(Number(event.target.value))}>
        {all.map((seconds) => (
          <option key={seconds} value={seconds}>
            {seconds === 0
              ? t('editor.trigger.debounceNone')
              : seconds < 60
                ? t('editor.duration.seconds', { count: seconds })
                : seconds < 3600
                  ? t('editor.duration.minutes', { count: seconds / 60 })
                  : t('editor.duration.hours', { count: seconds / 3600 })}
          </option>
        ))}
      </Select>
    </FormField>
  )
}

type Schedule = Extract<Trigger, { type: 'schedule' }>

function ScheduleFields({
  trigger,
  onChange,
  timeZone,
}: {
  trigger: Schedule
  onChange: (trigger: Schedule) => void
  timeZone: string
}) {
  const { t, i18n } = useTranslation('automations')
  const zone = timeZone
  const runs = useMemo(() => nextRuns(trigger, zone, new Date()), [trigger, zone])
  return (
    <div className="grid gap-3">
      <SegmentedControl<Schedule['every']>
        label={t('editor.schedule.every')}
        value={trigger.every}
        onValueChange={(every) =>
          onChange({
            ...trigger,
            every,
            time: every === 'interval' ? null : (trigger.time ?? '08:00'),
            weekday: every === 'weekly' ? (trigger.weekday ?? 'monday') : null,
            interval_minutes: every === 'interval' ? (trigger.interval_minutes ?? 60) : null,
          })
        }
        options={(['daily', 'weekly', 'interval'] as const).map((value) => ({
          value,
          label: t(`editor.schedule.${value}`),
        }))}
      />
      <div className="flex flex-wrap gap-3">
        {trigger.every === 'weekly' ? (
          <FormField label={t('editor.schedule.day')} className="min-w-36 flex-1">
            <Select
              value={trigger.weekday ?? 'monday'}
              onChange={(event) =>
                onChange({ ...trigger, weekday: event.target.value as Schedule['weekday'] })
              }
            >
              {WEEKDAYS.map((day) => (
                <option key={day} value={day}>
                  {t(`weekdays.${day}`)}
                </option>
              ))}
            </Select>
          </FormField>
        ) : null}
        {trigger.every !== 'interval' ? (
          <FormField label={t('editor.schedule.time')} className="w-32">
            <Input
              type="time"
              required
              value={trigger.time ?? '08:00'}
              onChange={(event) =>
                event.target.value && onChange({ ...trigger, time: event.target.value })
              }
            />
          </FormField>
        ) : (
          <FormField label={t('editor.schedule.interval')} className="min-w-40 flex-1">
            <Select
              value={trigger.interval_minutes ?? 60}
              onChange={(event) =>
                onChange({ ...trigger, interval_minutes: Number(event.target.value) })
              }
            >
              {INTERVALS.map((minutes) => (
                <option key={minutes} value={minutes}>
                  {scheduleText({ ...trigger, interval_minutes: minutes }, { t })}
                </option>
              ))}
            </Select>
          </FormField>
        )}
      </div>
      <div className="rounded-sm bg-subtle px-3 py-2">
        <p className="text-xs font-semibold text-fg-subtle">{t('editor.schedule.next')}</p>
        <ol className="mt-1 grid gap-0.5 text-sm tabular-nums">
          {runs.map((run) => (
            <li key={run.getTime()}>{formatRun(run, zone, i18n.language)}</li>
          ))}
        </ol>
        <p className="mt-1.5 text-xs text-fg-subtle">{t('editor.schedule.zone', { zone })}</p>
      </div>
    </div>
  )
}

// --- Conditions -----------------------------------------------------------------

type ConditionKind =
  'projects' | 'sources' | 'excluded' | 'connections' | 'level' | 'labels' | 'text'

function activeConditions(conditions: Conditions): ConditionKind[] {
  const active: ConditionKind[] = []
  if (conditions.project_ids.length) active.push('projects')
  if (conditions.source_types.length) active.push('sources')
  if (conditions.exclude_source_types.some((type) => type !== 'manual')) active.push('excluded')
  if (conditions.connection_ids.length) active.push('connections')
  if (conditions.min_level_rank != null || conditions.max_level_rank != null) active.push('level')
  if (conditions.labels.length) active.push('labels')
  if (conditions.text_contains !== null && conditions.text_contains !== undefined)
    active.push('text')
  return active
}

function clearCondition(conditions: Conditions, kind: ConditionKind): Conditions {
  switch (kind) {
    case 'projects':
      return { ...conditions, project_ids: [] }
    case 'sources':
      return { ...conditions, source_types: [] }
    case 'excluded':
      return {
        ...conditions,
        exclude_source_types: conditions.exclude_source_types.filter((type) => type === 'manual'),
      }
    case 'connections':
      return { ...conditions, connection_ids: [] }
    case 'level':
      return { ...conditions, min_level_rank: null, max_level_rank: null }
    case 'labels':
      return { ...conditions, labels: [] }
    case 'text':
      return { ...conditions, text_contains: null }
  }
}

export function ConditionsEditor({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const [added, setAdded] = useState<ConditionKind[]>([])
  const conditions = draft.conditions
  const set = (next: Conditions) => onChange({ ...draft, conditions: next })
  const active = [...new Set([...activeConditions(conditions), ...added])]
  const available = (
    ['projects', 'sources', 'excluded', 'connections', 'level', 'labels', 'text'] as const
  ).filter(
    (kind) =>
      !active.includes(kind) &&
      // A rule of one project only ever sees that project.
      !(kind === 'projects' && draft.project_id) &&
      !(kind === 'level' && workspace.kind === 'personal'),
  )
  const remove = (kind: ConditionKind) => {
    setAdded((current) => current.filter((item) => item !== kind))
    set(clearCondition(conditions, kind))
  }
  return (
    <div className="grid gap-3">
      {active.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('editor.conditions.none')}</p>
      ) : (
        <ul className="grid gap-3">
          {active.map((kind) => (
            <li key={kind} className="grid gap-1.5 rounded-sm border border-border p-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-fg-subtle">
                  {t(`editor.conditions.kinds.${kind}`)}
                </span>
                <button
                  type="button"
                  onClick={() => remove(kind)}
                  aria-label={t('editor.conditions.remove', {
                    name: t(`editor.conditions.kinds.${kind}`),
                  })}
                  className="grid size-5 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
                >
                  <X aria-hidden className={iconXs} />
                </button>
              </div>
              <ConditionField
                kind={kind}
                conditions={conditions}
                onChange={set}
                workspace={workspace}
              />
            </li>
          ))}
        </ul>
      )}
      {available.length ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="sm" variant="secondary" className="justify-self-start">
              <Plus aria-hidden />
              {t('editor.conditions.add')}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            {available.map((kind) => (
              <DropdownMenuItem
                key={kind}
                onSelect={() => setAdded((current) => [...current, kind])}
              >
                {t(`editor.conditions.kinds.${kind}`)}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  )
}

function ConditionField({
  kind,
  conditions,
  onChange,
  workspace,
}: {
  kind: ConditionKind
  conditions: Conditions
  onChange: (conditions: Conditions) => void
  workspace: Workspace
}) {
  const { t } = useTranslation('automations')
  const { t: tCommon } = useTranslation()
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const connections = useConnections(workspace.id).data ?? []
  const sourceName = useSourceName()
  const toggle = (values: string[], value: string, on: boolean) =>
    on ? [...new Set([...values, value])] : values.filter((item) => item !== value)
  switch (kind) {
    case 'projects':
      return (
        <CheckList
          items={projects.map((project) => ({ value: project.id, label: project.name }))}
          values={conditions.project_ids}
          onToggle={(value, on) =>
            onChange({ ...conditions, project_ids: toggle(conditions.project_ids, value, on) })
          }
        />
      )
    case 'sources':
    case 'excluded': {
      const key = kind === 'sources' ? 'source_types' : 'exclude_source_types'
      return (
        <div className="flex flex-wrap gap-1.5">
          {SOURCE_FILTERS.filter((type) => kind === 'sources' || type !== 'manual').map((type) => {
            const on = conditions[key].includes(type)
            return (
              <button
                key={type}
                type="button"
                aria-pressed={on}
                onClick={() =>
                  onChange({ ...conditions, [key]: toggle(conditions[key], type, !on) })
                }
                className={cn(
                  'inline-flex h-6 cursor-pointer items-center rounded-sm border border-border-strong px-2 text-xs font-medium',
                  'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
                  'aria-pressed:border-transparent aria-pressed:bg-secondary-soft aria-pressed:font-semibold aria-pressed:text-secondary-text',
                )}
              >
                {sourceName(type)}
              </button>
            )
          })}
        </div>
      )
    }
    case 'connections':
      return connections.length ? (
        <CheckList
          items={connections.map((connection) => ({
            value: connection.id,
            label: connection.name,
          }))}
          values={conditions.connection_ids}
          onToggle={(value, on) =>
            onChange({
              ...conditions,
              connection_ids: toggle(conditions.connection_ids, value, on),
            })
          }
        />
      ) : (
        <p className="text-sm text-fg-subtle">{t('editor.conditions.noConnections')}</p>
      )
    case 'level': {
      const low = levels.find((level) => level.rank === conditions.min_level_rank)
      const high = levels.find((level) => level.rank === conditions.max_level_rank)
      return (
        <div className="grid gap-2">
          <div className="flex flex-wrap items-end gap-2">
            {(['min_level_rank', 'max_level_rank'] as const).map((field) => (
              <FormField
                key={field}
                label={t(
                  `editor.conditions.${field === 'min_level_rank' ? 'levelFrom' : 'levelTo'}`,
                )}
                className="min-w-32 flex-1"
              >
                <Select
                  value={conditions[field] ?? ''}
                  onChange={(event) =>
                    onChange({
                      ...conditions,
                      [field]: event.target.value === '' ? null : Number(event.target.value),
                    })
                  }
                >
                  <option value="">{t('editor.conditions.anyLevel')}</option>
                  {levels.map((level) => (
                    <option key={level.rank} value={level.rank}>
                      {levelName(level, tCommon)}
                    </option>
                  ))}
                </Select>
              </FormField>
            ))}
          </div>
          {low || high ? (
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
              {low ? <LevelTag level={low} /> : null}
              {high && high.rank !== low?.rank ? <LevelTag level={high} /> : null}
            </div>
          ) : null}
        </div>
      )
    }
    case 'labels':
      return (
        <LabelInput
          labels={conditions.labels}
          onChange={(labels) => onChange({ ...conditions, labels })}
          label={t('editor.conditions.kinds.labels')}
        />
      )
    case 'text':
      return (
        <Input
          aria-label={t('editor.conditions.kinds.text')}
          autoFocus
          maxLength={200}
          placeholder={t('editor.conditions.textPlaceholder')}
          value={conditions.text_contains ?? ''}
          onChange={(event) => onChange({ ...conditions, text_contains: event.target.value })}
        />
      )
  }
}

function CheckList({
  items,
  values,
  onToggle,
}: {
  items: { value: string; label: string }[]
  values: string[]
  onToggle: (value: string, on: boolean) => void
}) {
  return (
    <div className="grid max-h-40 gap-1.5 overflow-y-auto">
      {items.map((item) => (
        <Checkbox
          key={item.value}
          label={<span className="text-sm">{item.label}</span>}
          checked={values.includes(item.value)}
          onCheckedChange={(checked) => onToggle(item.value, checked === true)}
        />
      ))}
    </div>
  )
}

/** Labels as quiet tags, typed one by one: Enter or a comma adds one. */
export function LabelInput({
  labels,
  onChange,
  label,
  suggestions = [],
}: {
  labels: string[]
  onChange: (labels: string[]) => void
  label: string
  suggestions?: string[]
}) {
  const { t } = useTranslation('automations')
  const [text, setText] = useState('')
  const add = (value: string) => {
    const clean = value.trim().slice(0, 60)
    if (!clean) return
    if (labels.some((item) => item.toLocaleLowerCase() === clean.toLocaleLowerCase())) {
      setText('')
      return
    }
    onChange([...labels, clean])
    setText('')
  }
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault()
      add(text)
    } else if (event.key === 'Backspace' && !text && labels.length) {
      onChange(labels.slice(0, -1))
    }
  }
  const left = suggestions.filter(
    (suggestion) =>
      !labels.some((item) => item.toLocaleLowerCase() === suggestion.toLocaleLowerCase()),
  )
  return (
    <div className="grid gap-2">
      <div className="flex min-h-(--control-md) flex-wrap items-center gap-1 rounded-sm border border-border-control bg-surface px-1.5 py-1 focus-within:border-focus focus-within:shadow-[inset_0_0_0_0.5px_var(--color-focus),0_0_0_3px_var(--color-focus-soft)]">
        {labels.map((item) => (
          <span
            key={item}
            className="inline-flex h-6 items-center gap-1 rounded-xs bg-muted pr-0.5 pl-2 text-xs font-medium"
          >
            {item}
            <button
              type="button"
              onClick={() => onChange(labels.filter((value) => value !== item))}
              aria-label={t('editor.labels.remove', { label: item })}
              className="grid size-4 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-border hover:text-fg"
            >
              <X aria-hidden className="size-3" />
            </button>
          </span>
        ))}
        <input
          aria-label={label}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          onBlur={() => add(text)}
          placeholder={labels.length ? '' : t('editor.labels.placeholder')}
          className="h-6 min-w-24 flex-1 bg-transparent px-1 text-sm outline-none placeholder:text-fg-subtle"
        />
      </div>
      {left.length ? (
        <div className="flex flex-wrap items-center gap-1">
          <span className="mr-1 text-xs text-fg-subtle">{t('editor.labels.suggestions')}</span>
          {left.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              onClick={() => add(suggestion)}
              className="inline-flex h-5 cursor-pointer items-center gap-0.5 rounded-xs border border-dashed border-border-control px-1.5 text-xs text-fg-muted hover:bg-subtle hover:text-fg"
            >
              <Plus aria-hidden className="size-3" />
              {suggestion}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}

// --- Action ---------------------------------------------------------------------

const ACTION_ICONS: Record<Exclude<ActionType, 'database_action'>, ReactNode> = {
  summarise: <TextQuote aria-hidden />,
  extract_facts: <Lightbulb aria-hidden />,
  classify: <Tags aria-hidden />,
  digest: <Newspaper aria-hidden />,
  notify: <Bell aria-hidden />,
  connection_action: <Plug aria-hidden />,
  living_block: <ListChecks aria-hidden />,
  webhook: <Webhook aria-hidden />,
}

export const STARTER_LABELS = [
  'decision',
  'incident',
  'bug',
  'feature request',
  'question',
  'meeting notes',
  'how-to',
  'announcement',
]

export function ActionEditor({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const action = draft.action
  const scheduled = draft.trigger.type === 'schedule' || draft.trigger.type === 'manual'
  const set = (next: Action) => onChange({ ...draft, action: next })
  if (action.type === 'database_action') return <p>{t(`database.${action.operation}`)}</p>
  const admin = isAdminRole(workspace.role)
  const types: Exclude<ActionType, 'database_action'>[] =
    action.type === 'living_block'
      ? ['living_block']
      : EDITABLE_ACTIONS.filter(
          (type) => admin || type === action.type || !ADMIN_ACTIONS.includes(type),
        )
  return (
    <div className="grid gap-4">
      {types.length > 1 ? (
        <OptionList
          compact
          label={t('editor.action.label')}
          value={action.type}
          onChange={(type) => set(action.type === type ? action : defaultAction(type))}
          options={types.map((type) => ({
            value: type,
            icon: ACTION_ICONS[type],
            label: t(`editor.action.types.${type}`),
            help:
              scheduled && EVENT_ONLY_ACTIONS.includes(type)
                ? t('editor.action.needsEvent')
                : t(`editor.action.typesHelp.${type}`),
            disabled: scheduled && EVENT_ONLY_ACTIONS.includes(type),
          }))}
        />
      ) : null}
      <ActionSettings draft={draft} onChange={onChange} workspace={workspace} />
    </div>
  )
}

function NumberField({
  label,
  help,
  value,
  min,
  max,
  onChange,
}: {
  label: string
  help?: string
  value: number
  min: number
  max: number
  onChange: (value: number) => void
}) {
  return (
    <FormField label={label} help={help} className="min-w-36 flex-1">
      <Input
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        value={Number.isFinite(value) ? value : ''}
        onChange={(event) => {
          const next = Number(event.target.value)
          if (event.target.value === '' || Number.isNaN(next)) return
          onChange(Math.min(max, Math.max(min, Math.round(next))))
        }}
      />
    </FormField>
  )
}

function ActionSettings({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const action = draft.action
  const set = (next: Action) => onChange({ ...draft, action: next })
  switch (action.type) {
    case 'summarise':
      return (
        <div className="flex flex-wrap gap-3">
          <NumberField
            label={t('editor.action.minChars')}
            help={t('editor.action.minCharsHelp')}
            value={action.min_chars}
            min={0}
            max={1_000_000}
            onChange={(min_chars) => set({ ...action, min_chars })}
          />
          <NumberField
            label={t('editor.action.maxWords')}
            value={action.max_words}
            min={10}
            max={300}
            onChange={(max_words) => set({ ...action, max_words })}
          />
        </div>
      )
    case 'extract_facts':
      return (
        <div className="grid gap-3">
          <div className="flex flex-wrap gap-3">
            <NumberField
              label={t('editor.action.minChars')}
              help={t('editor.action.minCharsHelp')}
              value={action.min_chars}
              min={0}
              max={1_000_000}
              onChange={(min_chars) => set({ ...action, min_chars })}
            />
            <NumberField
              label={t('editor.action.maxFacts')}
              value={action.max_facts}
              min={1}
              max={30}
              onChange={(max_facts) => set({ ...action, max_facts })}
            />
          </div>
          <p className="text-xs leading-snug text-fg-subtle">{t('editor.action.factsReview')}</p>
        </div>
      )
    case 'classify':
      return (
        <Block title={t('editor.action.labels')} help={t('editor.action.labelsHelp')}>
          <LabelInput
            labels={action.labels}
            onChange={(labels) => set({ ...action, labels })}
            label={t('editor.action.labels')}
            suggestions={STARTER_LABELS}
          />
          <Switch
            label={<span className="text-sm">{t('editor.action.multiple')}</span>}
            checked={action.multiple}
            onCheckedChange={(multiple) => set({ ...action, multiple })}
          />
        </Block>
      )
    case 'digest':
      return <DigestSettings draft={draft} onChange={onChange} workspace={workspace} />
    case 'notify':
      return <NotifySettings draft={draft} onChange={onChange} workspace={workspace} />
    case 'connection_action':
      return <ConnectionSettings draft={draft} onChange={onChange} workspace={workspace} />
    case 'webhook':
      return <WebhookSettings draft={draft} onChange={onChange} workspace={workspace} />
    case 'living_block':
      return (
        <div className="grid gap-3">
          <FormField label={t('living.instruction')} help={t('living.instructionHelp')}>
            <Textarea
              rows={3}
              maxLength={500}
              value={action.instruction}
              onChange={(event) => set({ ...action, instruction: event.target.value })}
            />
          </FormField>
          <ShapeField value={action.shape} onChange={(shape) => set({ ...action, shape })} />
          <ProjectScope
            workspace={workspace}
            value={action.project_ids}
            onChange={(project_ids) => set({ ...action, project_ids })}
          />
        </div>
      )
  }
}

/** How a living block lays out its answer: left to each refresh, or fixed. */
export function ShapeField({
  value,
  onChange,
}: {
  value: BlockShape
  onChange: (value: BlockShape) => void
}) {
  const { t } = useTranslation('automations')
  return (
    <FormField label={t('shape.label')} help={t(`shape.help.${value}`)}>
      <Select value={value} onChange={(event) => onChange(event.target.value as BlockShape)}>
        {BLOCK_SHAPE_KEYS.map((shape) => (
          <option key={shape} value={shape}>
            {t(`shape.options.${shape}`)}
          </option>
        ))}
      </Select>
    </FormField>
  )
}

/** Where a living block looks: every project the page allows, or some of them. */
export function ProjectScope({
  workspace,
  value,
  onChange,
}: {
  workspace: Workspace
  value: string[]
  onChange: (value: string[]) => void
}) {
  const { t } = useTranslation('automations')
  const projects = useProjects(workspace.id).data ?? []
  const some = value.length > 0
  return (
    <Block title={t('living.scope')} help={t('living.scopeHelp')}>
      <SegmentedControl<'all' | 'some'>
        label={t('living.scope')}
        value={some ? 'some' : 'all'}
        onValueChange={(next) =>
          onChange(next === 'all' ? [] : projects.slice(0, 1).map((project) => project.id))
        }
        options={[
          { value: 'all', label: t('living.scopeAll') },
          { value: 'some', label: t('living.scopeSome') },
        ]}
      />
      {some ? (
        <CheckList
          items={projects.map((project) => ({ value: project.id, label: project.name }))}
          values={value}
          onToggle={(id, on) => {
            const next = on ? [...value, id] : value.filter((item) => item !== id)
            if (next.length) onChange(next)
          }}
        />
      ) : null}
    </Block>
  )
}

function DigestSettings({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const action = draft.action as Extract<Action, { type: 'digest' }>
  const set = (next: typeof action) => onChange({ ...draft, action: next })
  const { channels } = usePostableChannels(workspace, draft.project_id)
  // An existing page is the choice while its page is being picked, before it has one.
  const [pickingPage, setPickingPage] = useState(false)
  const where =
    action.target === 'channel'
      ? 'channel'
      : action.per_project
        ? 'perProject'
        : action.page_id || pickingPage
          ? 'page'
          : 'new'
  return (
    <div className="grid gap-3">
      <OptionList<'new' | 'page' | 'perProject' | 'channel'>
        label={t('editor.digest.where')}
        value={where}
        onChange={(next) => {
          setPickingPage(next === 'page')
          set(
            next === 'channel'
              ? {
                  ...action,
                  target: 'channel',
                  per_project: false,
                  page_id: null,
                  conversation_id: action.conversation_id ?? channels[0]?.id ?? null,
                }
              : {
                  ...action,
                  target: 'page',
                  conversation_id: null,
                  per_project: next === 'perProject',
                  page_id: next === 'page' ? action.page_id : null,
                  approval: next === 'page' ? action.approval : null,
                },
          )
        }}
        options={[
          {
            value: 'new',
            icon: <Plus aria-hidden />,
            label: t('editor.digest.new'),
            help: t('editor.digest.newHelp'),
          },
          { value: 'page', icon: <FileText aria-hidden />, label: t('editor.digest.page') },
          ...(draft.project_id
            ? []
            : [
                {
                  value: 'perProject' as const,
                  icon: <Newspaper aria-hidden />,
                  label: t('editor.digest.perProject'),
                  help: t('editor.digest.perProjectHelp'),
                },
              ]),
          {
            value: 'channel',
            icon: <Hash aria-hidden />,
            label: t('editor.digest.channel'),
            help: channels.length ? t('editor.digest.channelHelp') : t('pickers.noChannels'),
            disabled: !channels.length && where !== 'channel',
          },
        ]}
      />
      {where === 'channel' ? (
        <>
          <ChannelPicker
            workspace={workspace}
            projectId={draft.project_id}
            value={action.conversation_id ?? null}
            onChange={(conversation_id) => set({ ...action, conversation_id })}
            label={t('pickers.channel')}
          />
          <FormField label={t('editor.digest.heading')}>
            <Input
              maxLength={120}
              value={action.title}
              onChange={(event) => set({ ...action, title: event.target.value })}
            />
          </FormField>
        </>
      ) : where === 'page' ? (
        <PagePicker
          workspace={workspace}
          projectId={draft.project_id}
          value={action.page_id}
          onChange={(page_id) => set({ ...action, page_id })}
        />
      ) : (
        <FormField label={t('editor.digest.title')}>
          <Input
            maxLength={120}
            value={action.title}
            onChange={(event) => set({ ...action, title: event.target.value })}
          />
        </FormField>
      )}
      <NumberField
        label={t('editor.digest.maxItems')}
        value={action.max_items}
        min={1}
        max={200}
        onChange={(max_items) => set({ ...action, max_items })}
      />
      <p className="text-xs leading-snug text-fg-subtle">{t('editor.digest.noModel')}</p>
      <DigestApproval
        action={action}
        onChange={set}
        workspace={workspace}
        available={where === 'page' || where === 'channel'}
      />
    </div>
  )
}

const VALIDITY_HOURS = [24, 48, 72, 168]

/** Hold the digest for a person to approve before it is written or posted. */
function DigestApproval({
  action,
  onChange,
  workspace,
  available,
}: {
  action: Extract<Action, { type: 'digest' }>
  onChange: (action: Extract<Action, { type: 'digest' }>) => void
  workspace: Workspace
  available: boolean
}) {
  const { t } = useTranslation('automations')
  const me = useMe().data
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data
  const people = choicesOf(members, me)
  const approval = action.approval
  const hours = approval
    ? [...new Set([...VALIDITY_HOURS, approval.valid_hours])].sort((a, b) => a - b)
    : VALIDITY_HOURS
  return (
    <Block
      title={t('editor.digest.approval.title')}
      help={t(available ? 'editor.digest.approval.help' : 'editor.digest.approval.unavailable')}
    >
      <Switch
        label={<span className="text-sm">{t('editor.digest.approval.toggle')}</span>}
        checked={Boolean(approval)}
        disabled={!available && !approval}
        onCheckedChange={(on) =>
          onChange({
            ...action,
            approval: on
              ? { approver_id: me?.user.id ?? people[0]?.value ?? '', valid_hours: 48 }
              : null,
          })
        }
      />
      {approval ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <FormField label={t('editor.digest.approval.approver')}>
            <Select
              value={approval.approver_id}
              onChange={(event) =>
                onChange({ ...action, approval: { ...approval, approver_id: event.target.value } })
              }
            >
              {people.map((person) => (
                <option key={person.value} value={person.value}>
                  {person.label}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField label={t('editor.digest.approval.validFor')}>
            <Select
              value={approval.valid_hours}
              onChange={(event) =>
                onChange({
                  ...action,
                  approval: { ...approval, valid_hours: Number(event.target.value) },
                })
              }
            >
              {hours.map((value) => (
                <option key={value} value={value}>
                  {value % 24
                    ? t('editor.duration.hours', { count: value })
                    : t('editor.duration.days', { count: value / 24 })}
                </option>
              ))}
            </Select>
          </FormField>
        </div>
      ) : null}
    </Block>
  )
}

function NotifySettings({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const me = useMe().data
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data
  const [filter, setFilter] = useState('')
  const action = draft.action as Extract<Action, { type: 'notify' }>
  const people = choicesOf(members, me)
  const shown = people.filter((person) =>
    `${person.label} ${person.email}`
      .toLocaleLowerCase()
      .includes(filter.trim().toLocaleLowerCase()),
  )
  return (
    <Block title={t('editor.notify.who')} help={t('editor.notify.help')}>
      {people.length > 6 ? (
        <Input
          aria-label={t('editor.notify.filter')}
          placeholder={t('editor.notify.filter')}
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      ) : null}
      <CheckList
        items={shown}
        values={action.user_ids}
        onToggle={(value, on) =>
          onChange({
            ...draft,
            action: {
              ...action,
              user_ids: on
                ? [...new Set([...action.user_ids, value])]
                : action.user_ids.filter((item) => item !== value),
            },
          })
        }
      />
      <ChannelPicker
        optional
        workspace={workspace}
        projectId={draft.project_id}
        value={action.conversation_id ?? null}
        onChange={(conversation_id) =>
          onChange({ ...draft, action: { ...action, conversation_id } })
        }
        label={t('editor.notify.channel')}
        help={t('editor.notify.channelHelp')}
      />
    </Block>
  )
}

/** The webhook a rule sends to and the fields it sends, besides the ids. */
function WebhookSettings({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const action = draft.action as Extract<Action, { type: 'webhook' }>
  const set = (next: typeof action) => onChange({ ...draft, action: next })
  const admin = isAdminRole(workspace.role)
  const webhooks = useWebhooks(workspace.id, admin)
  const reach = useWebhookReach(workspace)
  if (!admin) return <p className="text-sm text-fg-subtle">{t('editor.webhook.adminOnly')}</p>
  const list = webhooks.data ?? []
  if (webhooks.isSuccess && !list.length) {
    return <p className="text-sm text-fg-subtle">{t('editor.webhook.none')}</p>
  }
  const chosen = list.find((webhook) => webhook.id === action.webhook_id)
  const fields = action.fields ?? []
  return (
    <div className="grid gap-4">
      <FormField label={t('editor.webhook.webhook')} help={chosen ? reach(chosen) : undefined}>
        <Select
          value={action.webhook_id}
          onChange={(event) => set({ ...action, webhook_id: event.target.value })}
        >
          <option value="">{t('editor.webhook.choose')}</option>
          {list.map((webhook) => (
            <option key={webhook.id} value={webhook.id}>
              {webhook.name}
            </option>
          ))}
        </Select>
      </FormField>
      <Block title={t('editor.webhook.fields')} help={t('editor.webhook.fieldsHelp')}>
        <CheckList
          items={WEBHOOK_FIELDS.map((field) => ({
            value: field,
            label: t(`editor.webhook.fieldNames.${field}`),
          }))}
          values={fields}
          onToggle={(field, on) =>
            set({
              ...action,
              fields: WEBHOOK_FIELDS.filter((item) =>
                item === field ? on : fields.includes(item),
              ),
            })
          }
        />
        {fields.some((field) => CONTENT_FIELDS.includes(field)) ? (
          <p className="text-xs leading-snug text-warning-text">
            {t('editor.webhook.contentWarning')}
          </p>
        ) : null}
      </Block>
    </div>
  )
}

const ITEM_FIELDS = [
  'item.title',
  'item.url',
  'item.source_type',
  'item.item_type',
  'item.author_name',
  'item.occurred_at',
  'item.id',
  'item.project_id',
] as const
const MODEL_FIELDS = ['item.summary', 'item.labels'] as const

function ConnectionSettings({ draft, onChange, workspace }: PartEditorProps) {
  const { t } = useTranslation('automations')
  const action = draft.action as Extract<Action, { type: 'connection_action' }>
  const set = (next: typeof action) => onChange({ ...draft, action: next })
  const connections = (useConnections(workspace.id).data ?? []).filter((connection) =>
    hasCapability(connection, 'actions'),
  )
  const specs = useQuery({
    queryKey: sourceKeys.actions(action.connection_id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/actions', {
          params: { path: { connection_id: action.connection_id } },
        }),
      ),
    enabled: Boolean(action.connection_id),
  })
  const spec = specs.data?.find((item) => item.name === action.action)
  const properties = Object.entries(
    (
      spec?.input_schema as {
        properties?: Record<string, { title?: string; description?: string }>
      }
    )?.properties ?? {},
  )
  const required = new Set((spec?.input_schema as { required?: string[] })?.required ?? [])
  if (!connections.length) {
    return <p className="text-sm text-fg-subtle">{t('editor.connection.none')}</p>
  }
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap gap-3">
        <FormField label={t('editor.connection.connection')} className="min-w-40 flex-1">
          <Select
            value={action.connection_id}
            onChange={(event) =>
              set({
                ...action,
                connection_id: event.target.value,
                action: '',
                inputs: {},
                model_text_inputs: [],
              })
            }
          >
            <option value="">{t('editor.connection.choose')}</option>
            {connections.map((connection) => (
              <option key={connection.id} value={connection.id}>
                {connection.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('editor.connection.action')} className="min-w-40 flex-1">
          <Select
            value={action.action}
            disabled={!specs.data?.length}
            onChange={(event) =>
              set({ ...action, action: event.target.value, inputs: {}, model_text_inputs: [] })
            }
          >
            <option value="">{t('editor.connection.choose')}</option>
            {specs.data?.map((item) => (
              <option key={item.name} value={item.name}>
                {item.name}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
      {spec?.description ? <p className="text-xs text-fg-subtle">{spec.description}</p> : null}
      {properties.map(([name, field]) => (
        <TemplateField
          key={name}
          name={field.title ?? name}
          help={field.description}
          required={required.has(name)}
          value={action.inputs[name] ?? ''}
          allowModel={action.model_text_inputs.includes(name)}
          onChange={(value) => set({ ...action, inputs: { ...action.inputs, [name]: value } })}
          onAllowModel={(allow) =>
            set({
              ...action,
              model_text_inputs: allow
                ? [...new Set([...action.model_text_inputs, name])]
                : action.model_text_inputs.filter((item) => item !== name),
              inputs: allow
                ? action.inputs
                : {
                    ...action.inputs,
                    [name]: (action.inputs[name] ?? '').replace(
                      /\{\{\s*item\.(summary|labels)\s*\}\}/g,
                      '',
                    ),
                  },
            })
          }
        />
      ))}
    </div>
  )
}

/** A text input of a connection action, with the item fields it may use as insertable tokens. */
function TemplateField({
  name,
  help,
  required,
  value,
  allowModel,
  onChange,
  onAllowModel,
}: {
  name: string
  help?: string
  required: boolean
  value: string
  allowModel: boolean
  onChange: (value: string) => void
  onAllowModel: (allow: boolean) => void
}) {
  const { t } = useTranslation('automations')
  const id = useId()
  const insert = (field: string) => {
    const element = document.getElementById(id) as HTMLTextAreaElement | null
    const token = `{{${field}}}`
    if (!element) return onChange(value + token)
    const start = element.selectionStart ?? value.length
    const end = element.selectionEnd ?? value.length
    onChange(value.slice(0, start) + token + value.slice(end))
    requestAnimationFrame(() => {
      element.focus()
      element.setSelectionRange(start + token.length, start + token.length)
    })
  }
  const token = (field: string, model = false) => (
    <button
      key={field}
      type="button"
      onClick={() => insert(field)}
      className={cn(
        'inline-flex h-5 cursor-pointer items-center rounded-xs px-1.5 font-mono text-2xs',
        model
          ? 'border border-dashed border-border-control text-fg-muted hover:bg-subtle'
          : 'bg-muted text-fg-muted hover:bg-border hover:text-fg',
      )}
    >
      {t(
        `editor.connection.fields.${field.replace('item.', '')}` as 'editor.connection.fields.title',
      )}
    </button>
  )
  return (
    <div className="grid gap-1.5 rounded-sm border border-border p-2.5">
      <FormField
        id={id}
        label={
          <>
            {name}
            {required ? <span className="text-fg-subtle">*</span> : null}
          </>
        }
        help={help}
      >
        <Textarea rows={2} value={value} onChange={(event) => onChange(event.target.value)} />
      </FormField>
      <div className="flex flex-wrap items-center gap-1">
        <span className="mr-1 text-xs text-fg-subtle">{t('editor.connection.insert')}</span>
        {ITEM_FIELDS.map((field) => token(field))}
        {allowModel ? MODEL_FIELDS.map((field) => token(field, true)) : null}
      </div>
      <Switch
        label={<span className="text-xs">{t('editor.connection.allowModel')}</span>}
        checked={allowModel}
        onCheckedChange={onAllowModel}
      />
      {allowModel ? (
        <p className="text-xs leading-snug text-warning-text">
          <Trans t={t} i18nKey="editor.connection.modelWarning" />
        </p>
      ) : null}
    </div>
  )
}
