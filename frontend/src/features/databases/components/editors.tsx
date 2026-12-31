import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Command } from 'cmdk'
import {
  CalendarDays,
  Check,
  ChevronLeft,
  ChevronRight,
  FileText,
  Paperclip,
  Plus,
  Upload,
  X,
} from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { Spinner } from '@/components/ui/Spinner'
import { PageIcon } from '@/features/pages/PageIcon'
import { dateLabel } from '@/features/pages/editor/typedDates'
import { uploadAttachment } from '@/features/pages/page/upload'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { databaseKeys, linkablePages, queryPickerRows } from '../api'
import { InvitedTag } from '@/features/people/invited'
import { useDatabaseContext } from '../context'
import { useMentionChoices } from '../mentions'
import type { MentionChoice } from '../mentions'
import { useMoves, useRuleNames } from '../moves'
import {
  addDays,
  isDayString,
  isSameDay,
  monthGrid,
  parseIso,
  startOfMonth,
  toIsoDay,
  toIsoInstant,
  weekStartFor,
  addMonths,
} from '../model/dates'
import { moveOf, refusalText, rulesOf } from '../model/statusRules'
import { optionsOf } from '../model/types'
import type {
  DateValue,
  FileValue,
  MentionValue,
  Property,
  RelationValue,
  SelectOption,
} from '../model/types'
import { formatDate, formatNumberInput, parseDateText, parseNumber } from '../model/values'
import { OptionPill } from './look'

export type Direction = 'up' | 'down' | 'left' | 'right'

/** Types edited in place, in the cell itself; the others open a picker over it. */
export const INLINE_TYPES = new Set(['title', 'text', 'number', 'url', 'email', 'phone'])

export interface EditorProps {
  prop: Property
  value: unknown
  /** The value including queued edits, read when composing a change. */
  getCurrentValue?: () => unknown
  /** The key that started editing, typed into the field. */
  initial?: string
  /** Applies a value; `close` ends editing, `move` steps the cursor after. */
  onChange: (display: unknown, options?: { close?: boolean; move?: Direction }) => void
  onClose: (move?: Direction) => void
}

// --- In place ----------------------------------------------------------------

function initialText(prop: Property, value: unknown, locale: string): string {
  if (prop.type === 'number') {
    return typeof value === 'number' ? formatNumberInput(value, locale) : ''
  }
  return typeof value === 'string' ? value : ''
}

/**
 * Text, numbers, links, emails and phone numbers, typed in the cell. Enter
 * saves and moves down, Tab saves and moves right, Escape gives up. Long text
 * grows downwards and takes Shift+Enter for a new line.
 */
export function InlineEditor({
  prop,
  value,
  initial,
  onChange,
  onClose,
  tableRow,
  tableCol,
  savedDraft,
  onDraftChange,
  isDraftMoving,
  phone,
}: EditorProps & {
  tableRow?: number
  tableCol?: number
  savedDraft?: string
  onDraftChange?: (draft: string) => void
  isDraftMoving?: () => boolean
  phone?: boolean
}) {
  const { t, i18n } = useTranslation('databases')
  const multiline = prop.type === 'text'
  const [original] = useState(() => initialText(prop, value, i18n.language))
  const [draft, setDraft] = useState(savedDraft ?? initial ?? original)
  // Keys that arrived before the field had focus.
  const [seenInitial, setSeenInitial] = useState(initial)
  if (initial !== seenInitial) {
    setSeenInitial(initial)
    if (initial !== undefined && initial.startsWith(seenInitial ?? '')) {
      setDraft((current) => current + initial.slice((seenInitial ?? '').length))
    }
  }
  const [invalid, setInvalid] = useState(false)
  const field = useRef<HTMLTextAreaElement & HTMLInputElement>(null)
  const done = useRef(false)
  const dock = useRef<HTMLDivElement>(null)
  const [interacted, setInteracted] = useState(savedDraft !== undefined)
  const docked = phone && tableRow !== undefined

  useLayoutEffect(() => {
    if (!docked || !window.visualViewport) return
    const viewport = window.visualViewport
    const place = () => {
      const bottom = Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop)
      if (dock.current) dock.current.style.bottom = `${bottom}px`
    }
    place()
    viewport.addEventListener('resize', place)
    viewport.addEventListener('scroll', place)
    return () => {
      viewport.removeEventListener('resize', place)
      viewport.removeEventListener('scroll', place)
    }
  }, [docked])

  // A multi-line field is not controlled: React rewrites a controlled textarea's text at every
  // key, and the browser's undo then takes it back one letter at a time. So the text is only
  // written when it differs, before the field takes the focus.
  useLayoutEffect(() => {
    const element = field.current
    if (!element || !multiline) return
    if (element.value !== draft) element.value = draft
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 240)}px`
  }, [draft, multiline])

  useLayoutEffect(() => {
    const element = field.current
    if (!element) return
    element.focus()
    const end = element.value.length
    element.setSelectionRange(end, end)
  }, [])

  useLayoutEffect(() => {
    if (tableRow !== undefined && document.activeElement === document.body) {
      field.current?.focus({ preventScroll: true })
    }
  }, [tableRow, tableCol])

  function parsed(): { ok: boolean; value: unknown } {
    if (prop.type === 'number') {
      if (!draft.trim()) return { ok: true, value: null }
      const number = parseNumber(draft, i18n.language)
      return number === null ? { ok: false, value: null } : { ok: true, value: number }
    }
    if (prop.type === 'title') return { ok: true, value: draft.replace(/\s+/g, ' ').trim() }
    if (prop.type === 'text') return { ok: true, value: draft || null }
    return { ok: true, value: draft.trim() || null }
  }

  function commit(move?: Direction) {
    if (done.current) return
    if (draft === original) {
      done.current = true
      onClose(move)
      return
    }
    const result = parsed()
    if (!result.ok) {
      setInvalid(true)
      field.current?.focus()
      return
    }
    done.current = true
    const unchanged =
      result.value === (value ?? null) || (prop.type === 'title' && result.value === value)
    if (unchanged) onClose(move)
    else onChange(result.value, { close: true, move })
  }

  function onKeyDown(event: KeyboardEvent) {
    event.stopPropagation()
    if (
      !event.metaKey &&
      !event.ctrlKey &&
      !['Control', 'Meta', 'Shift', 'Alt'].includes(event.key)
    ) {
      setInteracted(true)
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      done.current = true
      onClose()
    } else if (
      event.key === 'Enter' &&
      !(multiline && event.shiftKey) &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault()
      commit('down')
    } else if (event.key === 'Tab') {
      event.preventDefault()
      commit(event.shiftKey ? 'left' : 'right')
    }
  }

  const common = {
    ref: field,
    value: draft,
    'aria-label': prop.name,
    'aria-invalid': invalid || undefined,
    'data-grid-clipboard': tableRow !== undefined && initial === undefined && !interacted,
    onPointerDown: () => setInteracted(true),
    onChange: (event: { target: { value: string } }) => {
      onDraftChange?.(event.target.value)
      setDraft(event.target.value)
      setInvalid(false)
      setInteracted(true)
    },
    onKeyDown,
    onBlur: (event: { relatedTarget: EventTarget | null }) => {
      // Moving a focused cell in the DOM can blur its field during a refresh.
      if (event.relatedTarget || !isDraftMoving?.()) commit()
    },
    className: cn(
      'block w-full resize-none bg-raised px-2 py-[9px] text-sm leading-[18px] text-fg caret-accent outline-none',
      prop.type === 'number' && 'text-right tabular-nums',
      docked && 'rounded-sm text-base',
    ),
  }
  const input = multiline ? (
    <textarea rows={1} {...common} value={undefined} />
  ) : (
    <input {...common} inputMode={prop.type === 'number' ? 'decimal' : undefined} />
  )
  const error = invalid ? (
    <p role="alert" className="border-t border-border px-2 py-1.5 text-xs text-danger-text">
      {t('cell.notANumber')}
    </p>
  ) : null
  if (docked) {
    return createPortal(
      <div
        ref={dock}
        className="glass fixed inset-x-0 bottom-(--bottom-inset) z-(--z-float) rounded-t-lg p-2"
      >
        <div className="mb-1 flex items-center justify-between gap-2 px-1 text-xs text-fg-muted">
          <span>{t('spreadsheet.editRow', { name: prop.name, row: tableRow + 1 })}</span>
          <div className="flex">
            <IconButton
              label={t('spreadsheet.previousCell')}
              icon={<ChevronLeft aria-hidden />}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => commit('left')}
            />
            <IconButton
              label={t('spreadsheet.nextCell')}
              icon={<ChevronRight aria-hidden />}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => commit('right')}
            />
          </div>
        </div>
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1 rounded-sm ring-1 ring-focus">{input}</div>
          <IconButton
            label={t('spreadsheet.saveCell')}
            icon={<Check aria-hidden />}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => commit()}
          />
        </div>
        {error}
      </div>,
      document.body,
    )
  }
  return (
    <div
      className={cn(
        'z-20 min-h-full bg-raised',
        tableRow === undefined
          ? 'absolute inset-x-0 top-0 rounded-xs shadow-pop ring-2 ring-focus'
          : 'relative -mx-2 min-w-0 flex-1',
        invalid && 'ring-2 ring-danger',
      )}
    >
      {input}
      {error}
    </div>
  )
}

// --- Pickers ---------------------------------------------------------------------

const itemClasses =
  'flex h-(--row-height) cursor-pointer items-center gap-2 rounded-xs px-2 text-sm font-medium select-none data-[selected=true]:bg-muted'

const groupClasses =
  '[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle'

function PickerShell({
  label,
  search,
  onSearch,
  onKeyDown,
  chips,
  children,
  footer,
  loading,
  placeholder,
}: {
  label: string
  placeholder?: string
  search: string
  onSearch: (value: string) => void
  onKeyDown?: (event: KeyboardEvent) => void
  chips?: ReactNode
  children: ReactNode
  footer?: ReactNode
  loading?: boolean
}) {
  const { t } = useTranslation('databases')
  return (
    <Command label={label} loop shouldFilter={false} onKeyDown={onKeyDown} className="w-72">
      <div className="flex min-h-10 flex-wrap items-center gap-1 border-b border-border px-2 py-1.5">
        {chips}
        <Command.Input
          autoFocus
          value={search}
          onValueChange={onSearch}
          placeholder={placeholder ?? t('picker.search')}
          className="h-7 min-w-16 flex-1 bg-transparent px-1 text-sm caret-accent outline-none placeholder:text-fg-subtle"
        />
        {loading ? <Spinner className="text-fg-subtle" /> : null}
      </div>
      <Command.List className="max-h-72 overflow-y-auto p-1">{children}</Command.List>
      {footer}
    </Command>
  )
}

function Hint({ children }: { children: ReactNode }) {
  return <div className="px-2 py-3 text-xs text-fg-subtle">{children}</div>
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : []
}

/**
 * Select, multi-select and status: pick an option, or type a new one and
 * press Enter to create it on the spot. A status with rules offers only where
 * its rows may go, and says what a move still waits for.
 */
export function OptionEditor({
  prop,
  value,
  getCurrentValue = () => value,
  initial,
  onChange,
  onClose,
  rows = [],
}: EditorProps & {
  /** The rows that change, as they are now. */
  rows?: { id: string; value: unknown }[]
}) {
  const { t } = useTranslation('databases')
  const { actions, propertyById, database } = useDatabaseContext()
  const live = propertyById(prop.id) ?? prop
  // A template goes nowhere: the row made from it does, once it is there.
  const ruled = rulesOf(live).length > 0 && rows.some((row) => row.id !== database.id)
  const moves = useMoves(database.id, rows, ruled)
  const names = useRuleNames(ruled ? live : undefined)
  const outcomes = new Map(
    (ruled ? optionsOf(live) : []).map((option) => [
      option.id,
      moveOf(live, rows, moves.data?.rows, option.id),
    ]),
  )
  const multi = live.type === 'multi_select'
  const selected = multi
    ? stringList(value)
    : typeof value === 'string'
      ? [value]
      : // Many rows that all stand there already.
        [...outcomes].filter(([, { total }]) => total === 0).map(([id]) => id)
  const options = optionsOf(live).filter((option) => {
    const outcome = outcomes.get(option.id)
    if (!outcome || selected.includes(option.id)) return true
    return !moves.isPending && (outcome.allowed > 0 || outcome.move !== undefined)
  })
  const [search, setSearch] = useState(initial ?? '')
  const [seenInitial, setSeenInitial] = useState(initial)
  if (initial !== seenInitial) {
    setSeenInitial(initial)
    if (initial) setSearch(initial)
  }
  const [creating, setCreating] = useState(false)
  const query = search.trim().toLocaleLowerCase()
  const shown = options.filter((option) => option.name.toLocaleLowerCase().includes(query))
  const exact = options.some((option) => option.name.toLocaleLowerCase() === query)
  const canCreate = query.length > 0 && !exact && live.type !== 'status' && !search.includes(',')
  const stuck = ruled && !moves.isPending && options.every(({ id }) => selected.includes(id))

  function pick(option: SelectOption) {
    if (multi) {
      const current = stringList(getCurrentValue())
      const next = current.includes(option.id)
        ? current.filter((id) => id !== option.id)
        : [...current, option.id]
      onChange(next)
      setSearch('')
    } else if (ruled && selected.includes(option.id)) {
      // Emptying a status is a move of its own, which its rules do not have.
      if (moveOf(live, rows, moves.data?.rows, null).allowed) onChange(null, { close: true })
      else onClose()
    } else {
      onChange(getCurrentValue() === option.id ? null : option.id, { close: true })
    }
  }

  async function create() {
    if (creating) return
    setCreating(true)
    const name = search.trim()
    const outcome = await actions.addOptions(live, [name])
    setCreating(false)
    const id = outcome?.ids.get(name.toLocaleLowerCase())
    if (!id) return
    setSearch('')
    if (multi) {
      const current = stringList(getCurrentValue())
      if (!current.includes(id)) onChange([...current, id])
    } else onChange(id, { close: true })
  }

  const groups: { key: string; label?: string; items: SelectOption[] }[] =
    live.type === 'status'
      ? (['to_do', 'in_progress', 'complete'] as const).map((group) => ({
          key: group,
          label: t(`status.${group}`),
          items: shown.filter((option) => (option.group ?? 'to_do') === group),
        }))
      : [{ key: 'all', items: shown }]

  return (
    <PickerShell
      label={live.name}
      placeholder={ruled ? t('moves.search') : undefined}
      search={search}
      onSearch={setSearch}
      loading={ruled && moves.isPending}
      onKeyDown={(event) => {
        if (event.key === 'Backspace' && !search && multi) {
          const current = stringList(getCurrentValue())
          if (current.length) {
            event.preventDefault()
            onChange(current.slice(0, -1))
          }
        } else if (event.key === 'Tab') {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
      chips={
        multi
          ? selected.map((id) => {
              const option = options.find((item) => item.id === id)
              if (!option) return null
              return (
                <OptionPill key={id} option={option}>
                  <button
                    type="button"
                    aria-label={t('picker.remove', { name: option.name })}
                    onClick={() =>
                      onChange(stringList(getCurrentValue()).filter((item) => item !== id))
                    }
                    className="-mr-0.5 grid size-3.5 cursor-pointer place-items-center rounded-xs opacity-70 hover:opacity-100"
                  >
                    <X aria-hidden className="size-3" />
                  </button>
                </OptionPill>
              )
            })
          : null
      }
      footer={
        ruled ? (
          <p className="border-t border-border px-3 py-2 text-xs text-fg-subtle">
            {t(moves.isPending ? 'moves.looking' : stuck ? 'moves.stuck' : 'moves.onlyAllowed')}
          </p>
        ) : null
      }
    >
      {options.length === 0 && !query && !ruled ? <Hint>{t('picker.noOptions')}</Hint> : null}
      {groups.map((group) =>
        group.items.length || (group.label && !query && !ruled) ? (
          <Command.Group key={group.key} heading={group.label} className={groupClasses}>
            {group.items.map((option) => {
              const outcome = outcomes.get(option.id)
              const here = selected.includes(option.id)
              const refused = Boolean(outcome && !outcome.allowed && !here)
              const rule = !here && outcome?.move?.rule
              const note = refused
                ? refusalText(outcome!.move, live, names, t)
                : outcome && !here && outcome.allowed < outcome.total
                  ? t('moves.some', { count: outcome.allowed, total: outcome.total })
                  : null
              return (
                <Command.Item
                  key={option.id}
                  value={option.id}
                  // Not `disabled`: the arrows would skip it, and with it the reason.
                  data-refused={refused || undefined}
                  onSelect={() => (refused ? undefined : pick(option))}
                  className={cn(
                    itemClasses,
                    outcome && 'h-auto min-h-(--row-height) py-1',
                    refused && 'cursor-not-allowed',
                  )}
                >
                  <span className="grid min-w-0 flex-1 gap-0.5">
                    <span className="flex min-w-0 items-center gap-2">
                      <OptionPill
                        option={option}
                        status={live.type === 'status'}
                        className={refused ? 'opacity-60' : undefined}
                      />
                      {rule && rule !== option.name ? (
                        <span className="truncate text-xs font-normal text-fg-muted">{rule}</span>
                      ) : null}
                    </span>
                    {note ? (
                      <span className="text-xs font-normal text-fg-muted">
                        {refused ? <span className="sr-only">{t('moves.notNow')} </span> : null}
                        {note}
                      </span>
                    ) : null}
                  </span>
                  {here ? <Check aria-hidden className="size-3.5 text-secondary-text" /> : null}
                </Command.Item>
              )
            })}
          </Command.Group>
        ) : null,
      )}
      {canCreate ? (
        <Command.Item value="__create" onSelect={() => void create()} className={itemClasses}>
          {creating ? <Spinner /> : <Plus aria-hidden className="size-3.5 text-fg-subtle" />}
          <span className="text-fg-muted">{t('picker.create')}</span>
          <OptionPill option={{ name: search.trim(), color: 'default' }} />
        </Command.Item>
      ) : null}
      {query && !shown.length && !canCreate ? <Hint>{t('picker.noMatch')}</Hint> : null}
    </PickerShell>
  )
}

/** People of the workspace. */
export function PersonEditor({
  prop,
  value,
  getCurrentValue = () => value,
  initial,
  onChange,
  onClose,
}: EditorProps) {
  const { t } = useTranslation('databases')
  const { t: tPeople } = useTranslation('people')
  const { members, me, invitedPeople = [], cells } = useDatabaseContext()
  const selected = stringList(value)
  const [search, setSearch] = useState(initial?.trim() ?? '')
  const people = useMemo(() => {
    const list = members.length
      ? members.map((member) => ({ id: member.user_id, name: member.name, email: member.email }))
      : [{ id: me.id, name: me.name, email: '' }]
    return [...list].sort((a, b) =>
      a.id === me.id ? -1 : b.id === me.id ? 1 : a.name.localeCompare(b.name),
    )
  }, [members, me])
  const query = search.trim().toLocaleLowerCase()
  const shown = people.filter((person) =>
    [person.name, person.email].some((text) => text.toLocaleLowerCase().includes(query)),
  )
  const waiting = invitedPeople.filter((person) =>
    person.email?.toLocaleLowerCase().includes(query),
  )
  const toggle = (id: string) => {
    const current = stringList(getCurrentValue())
    onChange(current.includes(id) ? current.filter((item) => item !== id) : [...current, id])
    setSearch('')
  }
  return (
    <PickerShell
      label={prop.name}
      search={search}
      onSearch={setSearch}
      onKeyDown={(event) => {
        if (event.key === 'Backspace' && !search) {
          const current = stringList(getCurrentValue())
          if (current.length) {
            event.preventDefault()
            onChange(current.slice(0, -1))
          }
        } else if (event.key === 'Tab') {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
      chips={selected.map((id) => {
        const invited = cells.invited?.(id)
        const name =
          people.find((person) => person.id === id)?.name ??
          (invited && cells.userName(id)) ??
          t('cell.someone')
        return (
          <span
            key={id}
            className="inline-flex h-6 max-w-full items-center gap-1 rounded-xs bg-muted pr-1 pl-0.5 text-xs font-medium"
          >
            {invited ? (
              <InvitedTag person={invited} name={name} />
            ) : (
              <>
                <Avatar name={name} userId={id} size="xs" decorative />
                {name}
              </>
            )}
            <button
              type="button"
              aria-label={t('picker.remove', { name })}
              onClick={() => onChange(stringList(getCurrentValue()).filter((item) => item !== id))}
              className="grid size-3.5 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:text-fg"
            >
              <X aria-hidden className="size-3" />
            </button>
          </span>
        )
      })}
    >
      {shown.map((person) => (
        <Command.Item
          key={person.id}
          value={person.id}
          onSelect={() => toggle(person.id)}
          className={itemClasses}
        >
          <Avatar name={person.name} userId={person.id} size="xs" decorative />
          <span className="min-w-0 flex-1 truncate">
            {person.name}
            {person.id === me.id ? (
              <span className="ml-1.5 text-xs font-normal text-fg-subtle">{t('picker.you')}</span>
            ) : null}
            {/* Tells two people with the same name apart. */}
            {person.email ? (
              <span className="ml-1.5 text-xs font-normal text-fg-subtle">{person.email}</span>
            ) : null}
          </span>
          {selected.includes(person.id) ? (
            <Check aria-hidden className="size-3.5 text-secondary-text" />
          ) : null}
        </Command.Item>
      ))}
      {waiting.length ? (
        <Command.Group heading={tPeople('invited.group')} className={groupClasses}>
          {waiting.map((person) => (
            <Command.Item
              key={person.id}
              value={person.id}
              onSelect={() => toggle(person.id)}
              className={itemClasses}
            >
              <span className="flex min-w-0 flex-1">
                <InvitedTag person={person} name={person.email ?? ''} />
              </span>
              {selected.includes(person.id) ? (
                <Check aria-hidden className="size-3.5 text-secondary-text" />
              ) : null}
            </Command.Item>
          ))}
        </Command.Group>
      ) : null}
      {!shown.length && !waiting.length ? <Hint>{t('picker.noMatch')}</Hint> : null}
    </PickerShell>
  )
}

/** Rows of the related database, found by title on the server. */
export function RelationEditor({
  prop,
  value,
  getCurrentValue = () => value,
  onChange,
  onClose,
}: EditorProps) {
  const { t } = useTranslation('databases')
  const client = useQueryClient()
  const targetId = (prop.config as { database_id?: string | null }).database_id ?? ''
  const selected = Array.isArray(value) ? (value as RelationValue[]) : []
  const currentSelection = () => {
    const current = getCurrentValue()
    return Array.isArray(current) ? (current as RelationValue[]) : []
  }
  const [search, setSearch] = useState('')
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(search.trim()), 150)
    return () => clearTimeout(timer)
  }, [search])
  const found = useQuery({
    queryKey: databaseKeys.picker(targetId, debounced),
    queryFn: ({ signal }) =>
      queryPickerRows(client, targetId, { search: debounced || null, limit: 30 }, signal),
    enabled: Boolean(targetId),
    staleTime: 10_000,
    placeholderData: (previous) => previous,
  })
  const ids = new Set(selected.map((row) => row.id))
  const candidates = (found.data?.rows ?? []).filter((row) => !ids.has(row.id))

  if (!targetId) return <Hint>{t('picker.noRelation')}</Hint>
  return (
    <PickerShell
      label={prop.name}
      search={search}
      onSearch={setSearch}
      loading={found.isFetching}
      onKeyDown={(event) => {
        if (event.key === 'Tab') {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
    >
      {selected.length ? (
        <Command.Group
          heading={t('picker.linked')}
          className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-1.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle"
        >
          {selected.map((row) => (
            <Command.Item
              key={row.id}
              value={`linked-${row.id}`}
              onSelect={() => onChange(currentSelection().filter((item) => item.id !== row.id))}
              className={itemClasses}
            >
              <RelationLabel row={row} />
              <X aria-hidden className="size-3.5 text-fg-subtle" />
            </Command.Item>
          ))}
        </Command.Group>
      ) : null}
      <Command.Group
        heading={t('picker.add')}
        className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-1.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle"
      >
        {candidates.map((row) => (
          <Command.Item
            key={row.id}
            value={row.id}
            onSelect={() => {
              const chosen = { id: row.id, title: row.title, icon: row.icon }
              if ((prop.config as { single?: boolean }).single) {
                onChange([chosen])
                onClose()
                return
              }
              const current = currentSelection()
              if (!current.some((item) => item.id === row.id)) onChange([...current, chosen])
              setSearch('')
            }}
            className={itemClasses}
          >
            <RelationLabel row={row} />
          </Command.Item>
        ))}
        {found.isSuccess && !candidates.length ? <Hint>{t('picker.noRows')}</Hint> : null}
        {found.isError ? <Hint>{errorMessage(found.error)}</Hint> : null}
      </Command.Group>
    </PickerShell>
  )
}

/** Standalone pages of the project, found by title on the server. */
export function PageEditor({
  prop,
  value,
  getCurrentValue = () => value,
  onChange,
  onClose,
}: EditorProps) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const selected = Array.isArray(value) ? (value as RelationValue[]) : []
  const currentSelection = () => {
    const current = getCurrentValue()
    return Array.isArray(current) ? (current as RelationValue[]) : []
  }
  const [search, setSearch] = useState('')
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(search.trim()), 150)
    return () => clearTimeout(timer)
  }, [search])
  const found = useQuery({
    queryKey: databaseKeys.pagePicker(database.id, debounced),
    queryFn: ({ signal }) => linkablePages(database.id, debounced, signal),
    staleTime: 10_000,
    placeholderData: (previous) => previous,
  })
  const ids = new Set(selected.map((page) => page.id))
  const candidates = (found.data ?? []).filter((page) => !ids.has(page.id))
  const headingClasses =
    '[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-1.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle'

  return (
    <PickerShell
      label={prop.name}
      search={search}
      onSearch={setSearch}
      loading={found.isFetching}
      onKeyDown={(event) => {
        if (event.key === 'Tab') {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
    >
      {selected.length ? (
        <Command.Group heading={t('picker.linked')} className={headingClasses}>
          {selected.map((page) => (
            <Command.Item
              key={page.id}
              value={`linked-${page.id}`}
              onSelect={() => onChange(currentSelection().filter((item) => item.id !== page.id))}
              className={itemClasses}
            >
              <RelationLabel row={page} />
              <X aria-hidden className="size-3.5 text-fg-subtle" />
            </Command.Item>
          ))}
        </Command.Group>
      ) : null}
      <Command.Group heading={t('picker.add')} className={headingClasses}>
        {candidates.map((page) => (
          <Command.Item
            key={page.id}
            value={page.id}
            onSelect={() => {
              const current = currentSelection()
              if (!current.some((item) => item.id === page.id))
                onChange([...current, { id: page.id, title: page.title, icon: page.icon }])
              setSearch('')
            }}
            className={itemClasses}
          >
            <RelationLabel row={page} />
          </Command.Item>
        ))}
        {found.isSuccess && !candidates.length ? <Hint>{t('picker.noPages')}</Hint> : null}
        {found.isError ? <Hint>{errorMessage(found.error)}</Hint> : null}
      </Command.Group>
    </PickerShell>
  )
}

/** People, days, and pages, rows and databases of any project, found by what is typed. */
export function MentionEditor({
  prop,
  value,
  getCurrentValue = () => value,
  initial,
  onChange,
  onClose,
}: EditorProps) {
  const { t } = useTranslation('databases')
  const mentionsOf = (current: unknown) =>
    Array.isArray(current) ? (current as MentionValue[]) : []
  const selected = mentionsOf(value)
  const [search, setSearch] = useState(initial?.trim().replace(/^@/, '') ?? '')
  const { days, people, pages, loading } = useMentionChoices(search)
  const ids = new Set(selected.map((item) => item.id))
  const groups = [
    { key: 'days', label: t('mention.days'), items: days },
    { key: 'people', label: t('mention.people'), items: people },
    { key: 'pages', label: t('mention.pages'), items: pages },
  ].map((group) => ({ ...group, items: group.items.filter((item) => !ids.has(item.id)) }))
  const headingClasses =
    '[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-1.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-subtle'

  return (
    <PickerShell
      label={prop.name}
      placeholder={t('mention.search')}
      search={search}
      onSearch={setSearch}
      loading={loading}
      onKeyDown={(event) => {
        if (event.key === 'Backspace' && !search) {
          const current = mentionsOf(getCurrentValue())
          if (current.length) {
            event.preventDefault()
            onChange(current.slice(0, -1))
          }
        } else if (event.key === 'Tab') {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
    >
      {groups.map((group) =>
        group.items.length ? (
          <Command.Group key={group.key} heading={group.label} className={headingClasses}>
            {group.items.map((item) => (
              <Command.Item
                key={item.id}
                value={item.id}
                onSelect={() => {
                  const current = mentionsOf(getCurrentValue())
                  const { id, kind, title, icon } = item
                  if (!current.some((other) => other.id === id))
                    onChange([...current, { id, kind, title, icon }])
                  setSearch('')
                }}
                className={itemClasses}
              >
                <MentionLabel item={item} />
              </Command.Item>
            ))}
          </Command.Group>
        ) : null,
      )}
      {/* Out of the way while searching, so Enter never takes one away. */}
      {selected.length && !search.trim() ? (
        <Command.Group heading={t('mention.chosen')} className={headingClasses}>
          {selected.map((item) => (
            <Command.Item
              key={item.id}
              value={`chosen-${item.id}`}
              aria-label={t('picker.remove', { name: item.title || t('untitled') })}
              onSelect={() =>
                onChange(mentionsOf(getCurrentValue()).filter((other) => other.id !== item.id))
              }
              className={itemClasses}
            >
              <MentionLabel item={item} />
              <X aria-hidden className="size-3.5 text-fg-subtle" />
            </Command.Item>
          ))}
        </Command.Group>
      ) : null}
      {search.trim() && !loading && groups.every((group) => !group.items.length) ? (
        <Hint>{t('picker.noMatch')}</Hint>
      ) : null}
    </PickerShell>
  )
}

function MentionLabel({ item }: { item: MentionChoice }) {
  const { t, i18n } = useTranslation('databases')
  return (
    <>
      {item.kind === 'person' ? (
        <Avatar name={item.title} userId={item.id.slice(1)} size="xs" decorative />
      ) : item.kind === 'date' ? (
        <CalendarDays aria-hidden className="size-3.5 text-fg-subtle" />
      ) : (
        <PageIcon kind={item.kind} icon={item.icon} className="size-3.5 text-fg-subtle" />
      )}
      <span className="min-w-0 flex-1 truncate">
        {item.kind === 'date' ? dateLabel(item.id, i18n.language) : item.title || t('untitled')}
        {item.hint ? (
          <>
            {' '}
            <span className="ml-0.5 text-xs font-normal text-fg-subtle">{item.hint}</span>
          </>
        ) : null}
      </span>
    </>
  )
}

function RelationLabel({ row }: { row: { title: string; icon: string | null } }) {
  const { t } = useTranslation('databases')
  return (
    <>
      {row.icon ? (
        <span aria-hidden className="w-4 text-center text-sm">
          {row.icon}
        </span>
      ) : (
        <FileText aria-hidden className="size-3.5 text-fg-subtle" />
      )}
      <span className={cn('min-w-0 flex-1 truncate', !row.title && 'text-fg-subtle')}>
        {row.title || t('untitled')}
      </span>
    </>
  )
}

/** Files of a cell: upload to the row, at its level and for its readers, open, remove. */
export function FilesEditor({
  prop,
  value,
  getCurrentValue = () => value,
  onChange,
  onFilesUploaded,
  rowLevel,
  pageId,
}: EditorProps & {
  rowLevel: number
  pageId: string
  onFilesUploaded?: (added: FileValue[]) => void
}) {
  const { t } = useTranslation('databases')
  const notify = useToast()
  const { project } = useDatabaseContext()
  const files = Array.isArray(value) ? (value as FileValue[]) : []
  const currentFiles = () => {
    const current = getCurrentValue()
    return Array.isArray(current) ? (current as FileValue[]) : []
  }
  const input = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(0)

  async function upload(list: FileList | null) {
    if (!list?.length) return
    const added: FileValue[] = []
    setUploading((count) => count + list.length)
    for (const file of Array.from(list)) {
      try {
        const url = await uploadAttachment(file, project.id, rowLevel, () => undefined, pageId)
        const id = /attachments\/([^/]+)\//.exec(url)?.[1]
        if (id) {
          added.push({ id, file_name: file.name, content_type: file.type, size_bytes: file.size })
        }
      } catch (error) {
        notify({
          tone: 'error',
          title: t('files.failed', { name: file.name }),
          description: errorMessage(error),
        })
      } finally {
        setUploading((count) => count - 1)
      }
    }
    if (added.length) {
      if (onFilesUploaded) onFilesUploaded(added)
      else onChange([...currentFiles(), ...added])
    }
  }

  return (
    <div className="w-72 p-1" role="group" aria-label={prop.name}>
      {files.length ? (
        <ul className="mb-1">
          {files.map((file) => (
            <li
              key={file.id}
              className="flex h-(--row-height) items-center gap-2 rounded-xs px-2 hover:bg-muted"
            >
              <Paperclip aria-hidden className="size-3.5 text-fg-subtle" />
              <a
                href={`/api/v1/attachments/${file.id}/content`}
                target="_blank"
                rel="noreferrer"
                className="min-w-0 flex-1 truncate text-sm font-medium hover:underline"
              >
                {file.file_name}
              </a>
              <IconButton
                size="xs"
                label={t('picker.remove', { name: file.file_name })}
                icon={<X aria-hidden className="size-3.5" />}
                onClick={() => onChange(currentFiles().filter((item) => item.id !== file.id))}
              />
            </li>
          ))}
        </ul>
      ) : (
        <Hint>{t('files.empty')}</Hint>
      )}
      <input
        ref={input}
        type="file"
        multiple
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => void upload(event.target.files)}
      />
      <Button
        autoFocus
        size="sm"
        variant="ghost"
        className="w-full justify-start"
        loading={uploading > 0}
        onClick={() => input.current?.click()}
      >
        <Upload aria-hidden className="size-3.5" />
        {t('files.upload')}
      </Button>
    </div>
  )
}

// --- Dates ------------------------------------------------------------------------

/**
 * A day or a span of days, with an optional time. Typing a date in the field
 * works as well as picking one: arrows move through the days, Enter picks.
 */
export function DateEditor({ prop, value, onChange, onClose }: EditorProps) {
  const { t, i18n } = useTranslation('databases')
  const locale = i18n.language
  const current = (value as DateValue | null) ?? null
  const [draft, setDraft] = useState<DateValue | null>(current)
  const [picking, setPicking] = useState<'start' | 'end'>('start')
  const withTime = draft ? !isDayString(draft.start) : false
  const hasEnd = Boolean(draft?.end)
  const focusDay = draft
    ? parseIso(picking === 'end' && draft.end ? draft.end : draft.start)
    : new Date()
  const [month, setMonth] = useState(() => startOfMonth(focusDay))
  const [cursor, setCursor] = useState(() => focusDay)
  const weekStart = weekStartFor(locale)
  const today = new Date()
  const grid = monthGrid(month, weekStart)
  const [text, setText] = useState(() =>
    current ? formatDate(current, { date_format: 'iso', time_format: '24h' }, locale) : '',
  )

  const apply = (next: DateValue | null, close = false) => {
    setDraft(next)
    setText(next ? formatDate(next, { date_format: 'iso', time_format: '24h' }, locale) : '')
    onChange(next, { close })
  }

  function withDay(iso: string | null, day: Date): string {
    if (!withTime || !iso) return toIsoDay(day)
    const time = parseIso(iso)
    const moment = new Date(
      day.getFullYear(),
      day.getMonth(),
      day.getDate(),
      time.getHours(),
      time.getMinutes(),
    )
    return toIsoInstant(moment)
  }

  function pickDay(day: Date) {
    setCursor(day)
    if (!draft || (picking === 'start' && !hasEnd)) {
      apply({ start: withDay(draft?.start ?? null, day), end: null }, !hasEnd && !withTime)
      return
    }
    if (picking === 'start') {
      const start = withDay(draft.start, day)
      const end = draft.end && draft.end < start ? start : draft.end
      apply({ start, end })
      setPicking('end')
    } else {
      const end = withDay(draft.end ?? draft.start, day)
      apply(end < draft.start ? { start: end, end: draft.start } : { start: draft.start, end })
      setPicking('start')
    }
  }

  function toggleEnd(on: boolean) {
    if (!draft) {
      const day = toIsoDay(today)
      apply({ start: day, end: on ? day : null })
    } else apply({ start: draft.start, end: on ? draft.start : null })
    setPicking(on ? 'end' : 'start')
  }

  function toggleTime(on: boolean) {
    const base = draft ?? { start: toIsoDay(today), end: null }
    const convert = (iso: string) => {
      const day = parseIso(iso)
      if (on) return toIsoInstant(new Date(day.getFullYear(), day.getMonth(), day.getDate(), 9, 0))
      return toIsoDay(day)
    }
    apply({ start: convert(base.start), end: base.end ? convert(base.end) : null })
  }

  function setTime(which: 'start' | 'end', time: string) {
    if (!draft) return
    const iso = which === 'start' ? draft.start : draft.end
    if (!iso) return
    const [hours, minutes] = time.split(':').map(Number)
    const day = parseIso(iso)
    const moment = toIsoInstant(
      new Date(day.getFullYear(), day.getMonth(), day.getDate(), hours ?? 0, minutes ?? 0),
    )
    apply(which === 'start' ? { ...draft, start: moment } : { ...draft, end: moment })
  }

  function onGridKey(event: KeyboardEvent) {
    const steps: Record<string, number> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -7,
      ArrowDown: 7,
    }
    if (event.key in steps) {
      event.preventDefault()
      const next = addDays(cursor, steps[event.key]!)
      setCursor(next)
      if (next.getMonth() !== month.getMonth()) setMonth(startOfMonth(next))
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      pickDay(cursor)
    } else if (event.key === 'PageUp' || event.key === 'PageDown') {
      event.preventDefault()
      const next = addMonths(cursor, event.key === 'PageUp' ? -1 : 1)
      setCursor(next)
      setMonth(startOfMonth(next))
    }
  }

  const timeOf = (iso: string | null | undefined) => {
    if (!iso || isDayString(iso)) return ''
    const date = parseIso(iso)
    return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  }

  const inSpan = (day: Date) => {
    if (!draft) return false
    const start = parseIso(draft.start)
    const end = draft.end ? parseIso(draft.end) : start
    const d = day.getTime()
    return (
      d >= new Date(start.getFullYear(), start.getMonth(), start.getDate()).getTime() &&
      d <= new Date(end.getFullYear(), end.getMonth(), end.getDate()).getTime()
    )
  }

  const weekdays = grid[0]!.map((day) =>
    new Intl.DateTimeFormat(locale, { weekday: 'narrow' }).format(day),
  )

  return (
    <div
      className="w-68 p-2"
      onKeyDown={(event) => {
        if (event.key === 'Tab' && event.target === event.currentTarget) {
          event.preventDefault()
          onClose(event.shiftKey ? 'left' : 'right')
        }
      }}
    >
      <input
        autoFocus
        aria-label={prop.name}
        value={text}
        placeholder={t('date.placeholder')}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            if (!text.trim()) {
              apply(null, true)
              return
            }
            const parsed = parseDateText(text, locale)
            if (parsed) {
              apply(parsed, true)
            }
          } else if (event.key === 'ArrowDown') {
            event.preventDefault()
            ;(
              event.currentTarget.parentElement?.querySelector('[role=grid]') as HTMLElement | null
            )?.focus()
          }
        }}
        className="mb-2 h-(--control-sm) w-full rounded-sm border border-border-control bg-surface px-2 text-sm caret-accent outline-none focus-visible:border-focus"
      />
      <div className="mb-1 flex items-center gap-1">
        <span className="flex-1 pl-1 text-sm font-semibold">
          {new Intl.DateTimeFormat(locale, { month: 'long', year: 'numeric' }).format(month)}
        </span>
        <IconButton
          size="xs"
          label={t('date.previous')}
          icon={<ChevronLeft aria-hidden className="size-3.5" />}
          onClick={() => setMonth(addMonths(month, -1))}
        />
        <IconButton
          size="xs"
          label={t('date.next')}
          icon={<ChevronRight aria-hidden className="size-3.5" />}
          onClick={() => setMonth(addMonths(month, 1))}
        />
      </div>
      <div
        role="grid"
        tabIndex={0}
        aria-label={t('date.calendar')}
        onKeyDown={onGridKey}
        className="rounded-sm outline-offset-2"
      >
        <div
          role="row"
          className="grid grid-cols-7 text-center text-2xs font-semibold text-fg-subtle"
        >
          {weekdays.map((day, index) => (
            <span role="columnheader" key={index} className="py-1">
              {day}
            </span>
          ))}
        </div>
        {grid.map((week, index) => (
          <div role="row" key={index} className="grid grid-cols-7">
            {week.map((day) => {
              const selected =
                draft &&
                (isSameDay(day, parseIso(draft.start)) ||
                  (draft.end && isSameDay(day, parseIso(draft.end))))
              return (
                <button
                  type="button"
                  role="gridcell"
                  tabIndex={-1}
                  key={day.toISOString()}
                  aria-selected={selected ? true : undefined}
                  onClick={() => pickDay(day)}
                  className={cn(
                    'grid h-8 cursor-pointer place-items-center text-xs tabular-nums transition-colors duration-(--duration-fast)',
                    day.getMonth() !== month.getMonth() ? 'text-fg-disabled' : 'text-fg',
                    inSpan(day) && 'bg-secondary-soft',
                    'hover:bg-muted',
                    isSameDay(day, cursor) && 'ring-1 ring-focus ring-inset',
                    isSameDay(day, today) && 'font-bold text-accent-text',
                    selected &&
                      'rounded-xs bg-secondary font-semibold text-on-secondary hover:bg-secondary-hover',
                  )}
                >
                  {day.getDate()}
                </button>
              )
            })}
          </div>
        ))}
      </div>
      <div className="mt-2 grid gap-2 border-t border-border pt-2 text-sm">
        <Switch
          checked={hasEnd}
          onCheckedChange={toggleEnd}
          label={t('date.endDate')}
          className="text-sm"
        />
        <Switch
          checked={withTime}
          onCheckedChange={toggleTime}
          label={t('date.includeTime')}
          className="text-sm"
        />
        {withTime && draft ? (
          <div className="flex items-center gap-2">
            <input
              type="time"
              aria-label={t('date.startTime')}
              value={timeOf(draft.start)}
              onChange={(event) => setTime('start', event.target.value)}
              className="h-(--control-xs) rounded-xs border border-border-control bg-surface px-1.5 text-xs"
            />
            {draft.end ? (
              <>
                <span aria-hidden>→</span>
                <input
                  type="time"
                  aria-label={t('date.endTime')}
                  value={timeOf(draft.end)}
                  onChange={(event) => setTime('end', event.target.value)}
                  className="h-(--control-xs) rounded-xs border border-border-control bg-surface px-1.5 text-xs"
                />
              </>
            ) : null}
          </div>
        ) : null}
        {hasEnd ? (
          <p className="text-xs text-fg-subtle">
            {picking === 'start' ? t('date.pickStart') : t('date.pickEnd')}
          </p>
        ) : null}
        <Button
          size="sm"
          variant="ghost"
          className="justify-start"
          onClick={() => apply(null, true)}
        >
          {t('date.clear')}
        </Button>
      </div>
    </div>
  )
}
