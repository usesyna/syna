import { useQuery } from '@tanstack/react-query'
import { CircleCheck, TriangleAlert } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/cn'
import { formulaCompletions, tokenAt } from '../model/formula'
import type { Completion } from '../model/formula'
import type { Property } from '../model/types'

interface FormulaEditorProps {
  databaseId: string
  properties: Property[]
  /** The property the formula belongs to, so that it cannot read itself. */
  propertyName?: string
  value: string
  onChange: (value: string) => void
  /** Reports whether the server accepts the formula. */
  onValidity?: (valid: boolean) => void
}

/**
 * A small code editor for formulas: completes property names and functions
 * as one types, checks the formula on the server while typing and points at
 * the problem in plain words.
 */
export function FormulaEditor({
  databaseId,
  properties,
  propertyName,
  value,
  onChange,
  onValidity,
}: FormulaEditorProps) {
  const { t } = useTranslation('databases')
  const field = useRef<HTMLTextAreaElement>(null)
  const [caret, setCaret] = useState(value.length)
  const [active, setActive] = useState(0)
  const [dismissed, setDismissed] = useState(false)
  const [debounced, setDebounced] = useState(value)

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), 250)
    return () => clearTimeout(timer)
  }, [value])

  const check = useQuery({
    queryKey: ['databases', databaseId, 'formula', debounced, propertyName ?? ''],
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/databases/{database_id}/formula/check', {
          params: { path: { database_id: databaseId } },
          body: { expression: debounced, property_name: propertyName ?? null },
        }),
      ),
    enabled: debounced.trim().length > 0,
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  })
  const settled = debounced === value && !check.isFetching
  const result = debounced.trim() ? check.data : undefined
  useEffect(() => {
    onValidity?.(Boolean(settled && result?.valid))
  }, [settled, result?.valid, onValidity])

  const names = properties.filter((prop) => prop.name !== propertyName).map((prop) => prop.name)
  const token = tokenAt(value, caret)
  const completions: Completion[] = dismissed
    ? []
    : formulaCompletions(token, names, {
        property: t('formula.property'),
        current: t('formula.current'),
        index: t('formula.index'),
        rowProperty: t('formula.rowProperty'),
      })
  const shownActive = Math.min(active, Math.max(0, completions.length - 1))

  useLayoutEffect(() => {
    const element = field.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.max(64, element.scrollHeight)}px`
  }, [value])

  function accept(completion: Completion) {
    const next = value.slice(0, token.start) + completion.insert + value.slice(caret)
    const position = token.start + completion.insert.length - (completion.caretBack ?? 0)
    onChange(next)
    setActive(0)
    requestAnimationFrame(() => {
      field.current?.focus()
      field.current?.setSelectionRange(position, position)
      setCaret(position)
    })
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!completions.length) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((shownActive + step + completions.length) % completions.length)
    } else if (event.key === 'Enter' || event.key === 'Tab') {
      event.preventDefault()
      accept(completions[shownActive]!)
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      setDismissed(true)
    }
  }

  const errorAt =
    result && !result.valid && typeof result.position === 'number' ? result.position : null

  return (
    <div className="grid gap-2">
      <div className="relative">
        <textarea
          ref={field}
          value={value}
          spellCheck={false}
          aria-label={t('formula.label')}
          aria-invalid={result && !result.valid ? true : undefined}
          aria-describedby="formula-status"
          aria-autocomplete="list"
          aria-expanded={completions.length > 0}
          onChange={(event) => {
            onChange(event.target.value)
            setCaret(event.target.selectionStart)
            setDismissed(false)
            setActive(0)
          }}
          onSelect={(event) => setCaret(event.currentTarget.selectionStart)}
          onKeyDown={onKeyDown}
          placeholder='if(prop("Done"), "✓", "")'
          className="block w-full resize-none rounded-sm border border-border-control bg-surface px-2.5 py-2 font-mono text-sm leading-relaxed text-fg caret-accent outline-none focus-visible:border-focus focus-visible:shadow-[inset_0_0_0_0.5px_var(--color-focus),0_0_0_3px_var(--color-focus-soft)] aria-invalid:border-danger"
        />
        {completions.length ? (
          <ul
            role="listbox"
            aria-label={t('formula.suggestions')}
            // In the flow, under the field: the status and help below stay readable.
            className="mt-1 max-h-52 overflow-y-auto glass rounded-lg p-1"
          >
            {completions.map((completion, index) => (
              <li
                key={`${completion.kind}-${completion.label}`}
                role="option"
                aria-selected={index === shownActive}
                onMouseDown={(event) => {
                  event.preventDefault()
                  accept(completion)
                }}
                className={cn(
                  'flex cursor-pointer items-baseline gap-2 rounded-md px-2 py-1 text-sm',
                  index === shownActive && 'bg-glass-accent',
                )}
              >
                <span className="font-mono font-medium">{completion.label}</span>
                <span className="min-w-0 flex-1 truncate text-xs text-fg-subtle">
                  {completion.detail}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      <p
        id="formula-status"
        aria-live="polite"
        className={cn(
          'flex min-h-5 items-start gap-1.5 text-xs',
          result && !result.valid ? 'text-danger-text' : 'text-fg-subtle',
        )}
      >
        {!value.trim() ? (
          t('formula.help')
        ) : !settled ? (
          <>
            <Spinner className="size-3.5" />
            {t('formula.checking')}
          </>
        ) : result?.valid ? (
          <>
            <CircleCheck aria-hidden className="mt-px size-3.5 shrink-0 text-success" />
            {t('formula.valid')}
          </>
        ) : result ? (
          <>
            <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
            <span>
              {errorAt !== null
                ? t('formula.errorAt', { error: result.error, position: errorAt + 1 })
                : result.error}
            </span>
          </>
        ) : null}
      </p>
      {errorAt !== null ? (
        <pre
          aria-hidden
          className="overflow-x-auto rounded-xs bg-subtle px-2 py-1 font-mono text-xs leading-relaxed text-fg-muted"
        >
          {value.slice(0, errorAt)}
          <mark className="rounded-xs bg-danger-soft text-danger-text">
            {value.slice(errorAt, errorAt + 1) || ' '}
          </mark>
          {value.slice(errorAt + 1)}
        </pre>
      ) : null}
    </div>
  )
}
