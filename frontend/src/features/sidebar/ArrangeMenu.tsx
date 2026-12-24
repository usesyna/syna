import { ArrowDown, ArrowUp, ArrowUpToLine, Ellipsis, EyeOff, RotateCw } from 'lucide-react'
import { useState } from 'react'
import type { KeyboardEvent, MouseEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { useSidebarArrangement } from './context'
import type { OrderedList } from './context'
import { canStep } from './layout'
import type { HideableKind, OrderKind } from './layout'

/**
 * The "…" of a row: shown on hover, on keyboard focus, and while its menu is open;
 * always on touch screens, where nothing hovers and the menu is the way to arrange.
 */
export const rowActions =
  'absolute top-1/2 right-1 z-10 hidden -translate-y-1/2 items-center gap-px group-focus-within/row:flex group-hover/row:flex has-[[data-state=open]]:flex [@media(hover:none)]:flex'
/** Room at the end of a row's link for the "…" that touch screens always show. */
export const roomForActions = '[@media(hover:none)]:pr-8'
/** What a row shows at its end gives way to the "…" on hover. */
export const yieldsToActions =
  'transition-opacity duration-(--duration-fast) group-focus-within/row:opacity-0 group-hover/row:opacity-0 group-has-[[data-state=open]]/row:opacity-0'

const PLACEMENTS = {
  overlay: rowActions,
  inline: 'flex',
  header:
    'flex opacity-0 transition-opacity duration-(--duration-fast) group-hover/row:opacity-100 focus-within:opacity-100 has-[[data-state=open]]:opacity-100 [@media(hover:none)]:opacity-100',
}

/**
 * The menu of a row also opens on right click and on the keyboard's context-menu
 * key or Shift+F10, from anywhere in the row.
 */
export function useRowMenu() {
  const [open, setOpen] = useState(false)
  const rowProps = {
    onContextMenu(event: MouseEvent) {
      event.preventDefault()
      event.stopPropagation()
      setOpen(true)
    },
    onKeyDown(event: KeyboardEvent) {
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
        event.preventDefault()
        event.stopPropagation()
        setOpen(true)
      }
    },
  }
  return { open, setOpen, rowProps }
}

/** Move and hide, for an entry or a section of the sidebar. */
export function ArrangeMenu({
  open,
  onOpenChange,
  kind,
  list,
  id,
  name,
  hideAs,
  section = false,
  sectionOf,
  placement = 'overlay',
  touch = true,
  children,
  className,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  kind: OrderKind
  list: OrderedList
  id: string
  name: string
  /** What hiding hides; no "Hide" without it (the groups inside Conversations). */
  hideAs?: HideableKind
  section?: boolean
  /** The section without a header of its own that this entry belongs to: it can be hidden here. */
  sectionOf?: { key: 'tools'; name: string }
  /**
   * `overlay`: over the end of a row with a link, shown on hover and focus.
   * `inline`: inside actions the row already shows on hover (a project's).
   * `header`: in a section header, always reachable with Tab, faint until hovered.
   */
  placement?: 'overlay' | 'inline' | 'header'
  /** Shown on touch screens too; off for fixed entries and headers, rarely arranged on a phone. */
  touch?: boolean
  /**
   * More items, after the moves and before hiding. As a function, it gets `later`, for an item
   * that opens a dialog once the menu has closed.
   */
  children?: ReactNode | ((later: (open: () => void) => void) => ReactNode)
  className?: string
}) {
  const { t } = useTranslation('sidebar')
  const arrangement = useSidebarArrangement()
  const { later, onCloseAutoFocus } = useOpenAfterMenu()
  if (!arrangement?.customisable) return null
  const visible = list.visible ?? list.order
  const move = (step: 'up' | 'down' | 'top') => arrangement.step(kind, list, id, step, name)
  return (
    <span className={cn(PLACEMENTS[placement], !touch && 'pointer-coarse:hidden!', className)}>
      <DropdownMenu open={open} onOpenChange={onOpenChange}>
        <DropdownMenuTrigger asChild>
          <IconButton
            size="xs"
            label={t(section ? 'menu.section' : 'menu.entry', { name })}
            icon={<Ellipsis aria-hidden className={iconSm} />}
            className="hover:not-disabled:bg-glass-hover active:not-disabled:bg-glass-active [@media(hover:none)]:text-fg-subtle/70"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-48" onCloseAutoFocus={onCloseAutoFocus}>
          {arrangement.status === 'error' ? (
            <>
              <p className="max-w-60 px-2 py-1.5 text-xs text-fg-muted">{t('menu.loadFailed')}</p>
              <DropdownMenuItem
                icon={<RotateCw aria-hidden />}
                disabled={arrangement.retrying}
                // Kept open, so the moves show up here once the layout arrives.
                onSelect={(event) => {
                  event.preventDefault()
                  arrangement.retry()
                }}
              >
                {t('menu.retry')}
              </DropdownMenuItem>
            </>
          ) : (
            <>
              <DropdownMenuItem
                icon={<ArrowUp aria-hidden />}
                disabled={!canStep(visible, id, 'up')}
                onSelect={() => move('up')}
              >
                {t('menu.moveUp')}
              </DropdownMenuItem>
              <DropdownMenuItem
                icon={<ArrowDown aria-hidden />}
                disabled={!canStep(visible, id, 'down')}
                onSelect={() => move('down')}
              >
                {t('menu.moveDown')}
              </DropdownMenuItem>
              <DropdownMenuItem
                icon={<ArrowUpToLine aria-hidden />}
                disabled={!canStep(visible, id, 'top')}
                onSelect={() => move('top')}
              >
                {t('menu.moveTop')}
              </DropdownMenuItem>
              {typeof children === 'function' ? children(later) : children}
              {hideAs ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    icon={<EyeOff aria-hidden />}
                    onSelect={() => arrangement.hide(hideAs, id, name)}
                  >
                    {t(hideAs === 'section' ? 'menu.hideSection' : 'menu.hide')}
                  </DropdownMenuItem>
                </>
              ) : null}
              {sectionOf ? (
                <DropdownMenuItem
                  icon={<EyeOff aria-hidden />}
                  onSelect={() => arrangement.hide('section', sectionOf.key, sectionOf.name)}
                >
                  {t('menu.hideTools')}
                </DropdownMenuItem>
              ) : null}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    </span>
  )
}
