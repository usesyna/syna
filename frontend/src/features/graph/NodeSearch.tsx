import { Search } from 'lucide-react'
import { useId, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Input } from '@/components/ui/Input'
import { useDebouncedValue, useSearch } from '@/features/search/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { graphNodeId } from './model'

/** Find a page or a memory by name and open the graph around it. */
export function NodeSearch({ onPick }: { onPick: (nodeId: string) => void }) {
  const { t } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState({ query: '', index: 0 })
  const query = useDebouncedValue(text.trim(), 200)
  const results = useSearch(query ? { q: query, workspace_id: [workspace.id] } : null)
  const listId = useId()
  const seen = new Set<string>()
  // One row for each node: a page and the memory that mirrors it are the same node.
  const hits = (results.data?.pages.flatMap((page) => page.hits) ?? [])
    .map((hit) => ({
      id: hit.page_id
        ? graphNodeId('page', hit.page_id)
        : hit.whiteboard_id
          ? graphNodeId('whiteboard', hit.whiteboard_id)
          : graphNodeId('item', hit.item_id),
      title: hit.title ?? '',
      project: hit.project_name,
    }))
    .filter((hit) => (seen.has(hit.id) ? false : (seen.add(hit.id), true)))
    .slice(0, 8)

  // The highlighted row starts at the top for each new query.
  const active = cursor.query === query ? cursor.index : 0
  const setActive = (move: (index: number) => number) => setCursor({ query, index: move(active) })

  function pick(id: string) {
    setOpen(false)
    setText('')
    onPick(id)
  }
  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((index) => Math.min(index + 1, hits.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((index) => Math.max(index - 1, 0))
    } else if (event.key === 'Enter' && hits[active]) {
      event.preventDefault()
      pick(hits[active].id)
    } else if (event.key === 'Escape' && open) {
      event.stopPropagation()
      setOpen(false)
    }
  }
  const showList = open && query.length > 0

  return (
    <div className="relative w-60 max-w-full shrink-0">
      <Search
        aria-hidden
        className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-fg-subtle"
      />
      <Input
        role="combobox"
        aria-label={t('search.label')}
        aria-expanded={showList}
        aria-controls={listId}
        aria-activedescendant={showList && hits[active] ? `${listId}-${active}` : undefined}
        autoComplete="off"
        className="pl-8"
        placeholder={t('search.placeholder')}
        value={text}
        onChange={(event) => {
          setText(event.target.value)
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
      />
      {showList ? (
        <ul
          id={listId}
          role="listbox"
          aria-label={t('search.label')}
          className="glass absolute top-full right-0 left-0 z-(--z-float) mt-1 grid gap-px rounded-lg p-1"
        >
          {hits.length ? (
            hits.map((hit, index) => (
              <li
                key={hit.id}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={index === active}
                // Pressing before the field loses focus keeps the choice from being lost.
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => pick(hit.id)}
                className={cn(
                  'flex cursor-pointer flex-col rounded-sm px-2 py-1.5 text-sm',
                  index === active ? 'bg-glass-accent' : 'hover:bg-glass-hover',
                )}
              >
                <span className="truncate font-medium text-fg">{hit.title || '—'}</span>
                <span className="truncate text-xs text-fg-subtle">{hit.project}</span>
              </li>
            ))
          ) : (
            <li role="option" aria-selected={false} className="px-2 py-2 text-sm text-fg-subtle">
              {results.isFetching ? t('search.searching') : t('search.none')}
            </li>
          )}
        </ul>
      ) : null}
    </div>
  )
}
