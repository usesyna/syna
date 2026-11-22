import { Search } from 'lucide-react'
import { useId, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Input } from '@/components/ui/Input'
import { useDebouncedValue, useSearch } from '@/features/search/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { NodeGlyph } from './NodeMark'
import { findNodes, graphNodeId, shapeOf } from './model'
import type { GraphNode, NodeShape } from './model'

interface Hit {
  id: string
  title: string
  detail: string | null
  shape: NodeShape | null
  icon?: string | null
  /** In the graph on screen: found there, not opened anew. */
  local: boolean
}

/**
 * Find something by name. What is in the graph on screen is found at once and brought into view
 * (`onLocate`); anything else the search finds opens the graph around it (`onPick`).
 */
export function NodeSearch({
  onPick,
  local = [],
  onLocate,
  labelOf = (node) => node.label,
}: {
  onPick: (nodeId: string) => void
  local?: GraphNode[]
  onLocate?: (nodeId: string) => void
  labelOf?: (node: GraphNode) => string
}) {
  const { t } = useTranslation('graph')
  const workspace = useCurrentWorkspace()
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [cursor, setCursor] = useState({ query: '', index: 0 })
  const query = useDebouncedValue(text.trim(), 200)
  const results = useSearch(query ? { q: query, workspace_id: [workspace.id] } : null)
  const listId = useId()
  const nearby: Hit[] = (onLocate ? findNodes(local, query, 6) : []).map((node) => ({
    id: node.id,
    title: labelOf(node),
    detail: t(`shapes.${shapeOf(node)}`),
    shape: shapeOf(node),
    icon: node.icon,
    local: true,
  }))
  const seen = new Set(nearby.map((hit) => hit.id))
  // One row for each node: a page and the memory that mirrors it are the same node.
  const elsewhere: Hit[] = (results.data?.pages.flatMap((page) => page.hits) ?? [])
    .map((hit) => ({
      id: hit.page_id
        ? graphNodeId('page', hit.page_id)
        : hit.whiteboard_id
          ? graphNodeId('whiteboard', hit.whiteboard_id)
          : graphNodeId('item', hit.item_id),
      title: hit.title ?? '',
      detail: hit.project_name,
      shape: hit.whiteboard_id ? ('whiteboard' as const) : null,
      icon: hit.whiteboard_id ? hit.icon : null,
      local: false,
    }))
    .filter((hit) => (seen.has(hit.id) ? false : (seen.add(hit.id), true)))
    .slice(0, Math.max(3, 8 - nearby.length))
  const hits = [...nearby, ...elsewhere]

  // The highlighted row starts at the top for each new query.
  const active = cursor.query === query ? cursor.index : 0
  const setActive = (move: (index: number) => number) => setCursor({ query, index: move(active) })

  function pick(hit: Hit) {
    setOpen(false)
    setText('')
    if (hit.local && onLocate) onLocate(hit.id)
    else onPick(hit.id)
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
      pick(hits[active])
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
                onClick={() => pick(hit)}
                className={cn(
                  'flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm',
                  index === active ? 'bg-glass-accent' : 'hover:bg-glass-hover',
                  index > 0 &&
                    hit.local !== hits[index - 1]!.local &&
                    'mt-1 border-t border-glass-divider pt-2',
                )}
              >
                {hit.shape ? <NodeGlyph shape={hit.shape} icon={hit.icon} size={20} /> : null}
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate font-medium text-fg">{hit.title || '—'}</span>
                  <span className="truncate text-xs text-fg-subtle">
                    {hit.local
                      ? `${t('search.inGraph')} · ${hit.detail}`
                      : onLocate
                        ? [t('search.elsewhere'), hit.detail].filter(Boolean).join(' · ')
                        : hit.detail}
                  </span>
                </span>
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
