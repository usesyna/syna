import {
  ChevronLeft,
  ChevronRight,
  Copy,
  FileText,
  Layers,
  Lock,
  LockOpen,
  PencilLine,
  Plus,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { useRef, useState } from 'react'
import type { DragEvent, KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import { useAnnounce } from '../components/Announcer'
import { useCanManageView, useDatabaseContext } from '../context'
import type { Layout, View } from '../model/types'
import { initialConfig, LAYOUT_ICONS, LAYOUTS } from './layouts'

/**
 * The views of the database as tabs: switch, add, rename, duplicate, reorder, delete. The view
 * of a block in a page stands alone: it is renamed, or left for the database's views.
 */
export function ViewTabs({
  view,
  onSelect,
  onNewOwnView,
  onLeaveOwnView,
}: {
  view: View
  onSelect: (id: string) => void
  /** Makes a view that belongs to the page from the view shown. */
  onNewOwnView?: () => void
  /** Goes back from the page's own view to the database's views. */
  onLeaveOwnView?: () => void
}) {
  const { t } = useTranslation('databases')
  const { database, canEdit, actions } = useDatabaseContext()
  const canEditView = useCanManageView()
  const announce = useAnnounce()
  const own = Boolean(view.page_id)
  const views = own ? [view] : database.views
  const [renaming, setRenaming] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [dragging, setDragging] = useState<string | null>(null)
  const [dropBefore, setDropBefore] = useState<string | null | undefined>(undefined)
  const [menuFor, setMenuFor] = useState<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const canDrag = canEditView && !own

  async function create(layout: Layout) {
    setAdding(false)
    const created = await actions.createView(
      t(`layouts.${layout}`),
      layout,
      initialConfig(layout, database),
    )
    if (created) {
      onSelect(created.id)
      announce(t('view.created', { name: created.name }))
    }
  }

  async function duplicate(source: View) {
    const copy = await actions.duplicateView(source.id, t('view.copyName', { name: source.name }))
    if (!copy) return
    onSelect(copy.id)
  }

  function shift(source: View, step: -1 | 1) {
    const index = views.findIndex((item) => item.id === source.id)
    const target = index + step
    if (target < 0 || target >= views.length) return
    const beforeId = step === -1 ? views[target]!.id : (views[target + 1]?.id ?? null)
    void actions.moveView(source.id, beforeId)
    announce(t('view.moved', { name: source.name, position: target + 1 }))
  }

  function endDrag() {
    setDragging(null)
    setDropBefore(undefined)
  }

  function drop(event: DragEvent) {
    if (!dragging) return
    event.preventDefault()
    const index = views.findIndex((item) => item.id === dragging)
    const unchanged = dropBefore === undefined || dropBefore === views[index + 1]?.id
    if (!unchanged && dropBefore !== dragging) void actions.moveView(dragging, dropBefore)
    endDrag()
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    const tabs = Array.from(list.current?.querySelectorAll<HTMLElement>('[role=tab]') ?? [])
    const index = tabs.indexOf(document.activeElement as HTMLElement)
    if (index === -1) return
    event.preventDefault()
    const next = tabs[(index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length]
    next?.focus()
  }

  return (
    <div
      className="flex min-w-0 items-end gap-1 border-b border-border"
      onDragOver={(event) => {
        // Over the empty room after the tabs: the end of the row.
        if (!dragging) return
        event.preventDefault()
        setDropBefore(null)
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          setDropBefore(undefined)
      }}
      onDrop={drop}
    >
      <div
        ref={list}
        role="tablist"
        aria-label={t('view.tabs')}
        onKeyDown={onKeyDown}
        className="-mb-px flex min-w-0 items-end gap-1 overflow-x-auto [scrollbar-width:none]"
      >
        {views.map((item) => {
          const Icon = LAYOUT_ICONS[item.layout]
          const active = item.id === view.id
          if (renaming === item.id) {
            return (
              <RenameTab
                key={item.id}
                view={item}
                onDone={(name) => {
                  setRenaming(null)
                  if (name && name !== item.name) void actions.updateView(item.id, { name })
                }}
              />
            )
          }
          const index = views.findIndex((other) => other.id === item.id)
          const tab = (
            <button
              type="button"
              role="tab"
              aria-selected={active}
              aria-haspopup={canEditView && active ? 'menu' : undefined}
              tabIndex={active ? 0 : -1}
              onClick={
                active
                  ? canEditView
                    ? () => setMenuFor(item.id)
                    : undefined
                  : () => onSelect(item.id)
              }
              className={cn(
                'relative inline-flex h-9 max-w-52 shrink-0 cursor-pointer focus-visible:outline-offset-[-2px] items-center gap-1.5 rounded-t-sm px-2 text-sm font-medium whitespace-nowrap text-fg-subtle transition-colors duration-(--duration-fast)',
                'hover:text-fg',
                active &&
                  'font-semibold text-fg after:absolute after:inset-x-1 after:bottom-0 after:h-0.5 after:rounded-full after:bg-fg',
                dragging === item.id && 'opacity-50',
              )}
            >
              <Icon aria-hidden className="size-3.5" />
              <span className="truncate">{item.name}</span>
              {item.config.locked ? (
                <>
                  <Lock aria-hidden className="size-3 shrink-0 text-fg-subtle" />
                  <span className="sr-only">{t('view.locked')}</span>
                </>
              ) : null}
              {item.has_missing_properties ? (
                <>
                  <TriangleAlert aria-hidden className="size-3.5 shrink-0 text-warning-text" />
                  <span className="sr-only">{t('view.missingPropertiesLabel')}</span>
                </>
              ) : null}
            </button>
          )
          // The drag lives on a wrapper: some browsers do not drag a button, and the menu opens
          // on click, since opening it when the pointer goes down would swallow the drag.
          return (
            <div
              key={item.id}
              className="relative flex shrink-0 items-end"
              draggable={canDrag}
              onDragStart={(event) => {
                setDragging(item.id)
                event.dataTransfer.effectAllowed = 'move'
                event.dataTransfer.setData('text/plain', item.name)
              }}
              onDragOver={(event) => {
                if (!dragging) return
                event.preventDefault()
                event.stopPropagation()
                if (dragging === item.id) {
                  setDropBefore(undefined)
                  return
                }
                const box = event.currentTarget.getBoundingClientRect()
                setDropBefore(
                  event.clientX > box.left + box.width / 2
                    ? (views[index + 1]?.id ?? null)
                    : item.id,
                )
              }}
              onDragEnd={endDrag}
            >
              {dropBefore === item.id ? <DropMark className="-left-1" /> : null}
              {dropBefore === null && dragging && index === views.length - 1 ? (
                <DropMark className="-right-1" />
              ) : null}
              {canEditView && active ? (
                <DropdownMenu
                  open={menuFor === item.id}
                  onOpenChange={(open) => setMenuFor(open ? item.id : null)}
                >
                  <DropdownMenuTrigger asChild>
                    <span aria-hidden className="pointer-events-none absolute inset-0" />
                  </DropdownMenuTrigger>
                  {tab}
                  <DropdownMenuContent
                    align="start"
                    onCloseAutoFocus={(event) => {
                      event.preventDefault()
                      list.current?.querySelector<HTMLElement>('[role=tab][tabindex="0"]')?.focus()
                    }}
                  >
                    <DropdownMenuItem
                      icon={<PencilLine aria-hidden />}
                      onSelect={() => setRenaming(item.id)}
                    >
                      {t('view.rename')}
                    </DropdownMenuItem>
                    {item.layout === 'form' ? null : (
                      <DropdownMenuItem
                        icon={item.config.locked ? <LockOpen aria-hidden /> : <Lock aria-hidden />}
                        onSelect={() =>
                          void actions.updateView(item.id, {
                            config: { locked: !item.config.locked },
                          })
                        }
                      >
                        {item.config.locked ? t('view.unlock') : t('view.lock')}
                      </DropdownMenuItem>
                    )}
                    {own ? (
                      onLeaveOwnView ? (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem icon={<Layers aria-hidden />} onSelect={onLeaveOwnView}>
                            {t('view.useDatabaseViews')}
                          </DropdownMenuItem>
                        </>
                      ) : null
                    ) : (
                      <>
                        <DropdownMenuItem
                          icon={<Copy aria-hidden />}
                          onSelect={() => void duplicate(item)}
                        >
                          {t('view.duplicate')}
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                          icon={<ChevronLeft aria-hidden />}
                          disabled={index === 0}
                          onSelect={() => shift(item, -1)}
                        >
                          {t('view.moveLeft')}
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          icon={<ChevronRight aria-hidden />}
                          disabled={index === views.length - 1}
                          onSelect={() => shift(item, 1)}
                        >
                          {t('view.moveRight')}
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                          danger
                          icon={<Trash2 aria-hidden />}
                          disabled={views.length <= 1}
                          onSelect={() => {
                            const next = views[index + 1] ?? views[index - 1]
                            if (next) onSelect(next.id)
                            void actions.deleteView(item, (restored) => onSelect(restored.id))
                          }}
                        >
                          {t('view.delete')}
                        </DropdownMenuItem>
                      </>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              ) : (
                tab
              )}
            </div>
          )
        })}
      </div>
      {!own && (canEdit || onNewOwnView) ? (
        <Popover open={adding} onOpenChange={setAdding}>
          <PopoverTrigger asChild>
            <button
              type="button"
              aria-label={t('view.add')}
              className="mb-1 grid size-7 shrink-0 cursor-pointer place-items-center rounded-sm text-fg-subtle transition-colors duration-(--duration-fast) hover:bg-muted hover:text-fg"
            >
              <Plus aria-hidden className="size-4" />
            </button>
          </PopoverTrigger>
          <PopoverContent className="w-56 p-1" align="start">
            {canEdit ? (
              <>
                <p className="px-2 pt-1 pb-1.5 text-xs font-semibold text-fg-subtle">
                  {t('view.addLead')}
                </p>
                {LAYOUTS.map((layout) => {
                  const Icon = LAYOUT_ICONS[layout]
                  return (
                    <button
                      key={layout}
                      type="button"
                      onClick={() => void create(layout)}
                      className={addClasses}
                    >
                      <Icon aria-hidden className="size-4 text-fg-subtle" />
                      {t(`layouts.${layout}`)}
                    </button>
                  )
                })}
              </>
            ) : null}
            {onNewOwnView ? (
              <div className={cn(canEdit && 'mt-1 border-t border-glass-divider pt-1')}>
                <button
                  type="button"
                  onClick={() => {
                    setAdding(false)
                    onNewOwnView()
                  }}
                  className={addClasses}
                >
                  <FileText aria-hidden className="size-4 text-fg-subtle" />
                  {t('view.forThisPage')}
                </button>
              </div>
            ) : null}
          </PopoverContent>
        </Popover>
      ) : null}
    </div>
  )
}

function DropMark({ className }: { className: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        'pointer-events-none absolute inset-y-2 z-10 w-0.5 rounded-full bg-secondary',
        className,
      )}
    />
  )
}

const addClasses =
  'flex h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm font-medium hover:bg-glass-hover focus-visible:bg-glass-hover focus-visible:outline-none'

function RenameTab({ view, onDone }: { view: View; onDone: (name: string) => void }) {
  const { t } = useTranslation('databases')
  const [name, setName] = useState(view.name)
  return (
    <input
      autoFocus
      aria-label={t('view.name')}
      value={name}
      maxLength={120}
      onFocus={(event) => event.target.select()}
      onChange={(event) => setName(event.target.value)}
      onBlur={() => onDone(name.trim())}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          onDone(name.trim())
        } else if (event.key === 'Escape') {
          event.preventDefault()
          onDone(view.name)
        }
      }}
      className="mb-1 h-7 w-40 rounded-sm border border-border-control bg-surface px-2 text-sm font-semibold caret-accent outline-none focus-visible:border-focus"
    />
  )
}
