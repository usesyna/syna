import type { UseQueryResult } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { isApiError } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Dialog, DialogContent, DialogHeader } from '@/components/ui/Dialog'

// Where focus returns when the rows close: the first link that opened one, else its table.
const origins: { link: HTMLElement; table: HTMLElement | null }[] = []

/** The row open over the page, kept in the `row` search parameter of the address. */
export function useRowParam() {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const { state } = useLocation()
  return {
    row: params.get('row'),
    open(id: string, link: HTMLElement, view: string | null) {
      origins.push({ link, table: link.closest<HTMLElement>('[role="region"]') })
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.set('row', id)
          if (view) next.set('view', view)
          else next.delete('view')
          return next
        },
        { state: { rowOpened: true } },
      )
    },
    close() {
      // A row opened here goes back to the page it came from; one in the address just loses it.
      if ((state as { rowOpened?: boolean } | null)?.rowOpened) navigate(-1)
      else
        setParams(
          (prev) => {
            const next = new URLSearchParams(prev)
            next.delete('row')
            return next
          },
          { replace: true },
        )
    },
  }
}

function restoreFocus(event: Event) {
  // Moving to another row keeps the way back: focus returns only when no row is left open.
  if (new URLSearchParams(window.location.search).has('row')) return
  const found = origins[0]
  origins.length = 0
  if (!found) return
  event.preventDefault()
  const target = found.link.isConnected ? found.link : found.table
  if (!target?.isConnected) return
  if (!target.hasAttribute('tabindex') && target !== found.link) target.tabIndex = -1
  target.focus()
}

/** A database row opened over the page, in the theme of the page it was opened from. */
export function RowDialog<T>({
  title,
  query,
  onClose,
  children,
}: {
  title: string
  query: UseQueryResult<T, unknown>
  onClose: () => void
  children: (data: T) => ReactNode
}) {
  const { t } = useTranslation('sites')
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  const gone = query.isError && isApiError(query.error, 404)
  return (
    <>
      <span ref={setAnchor} hidden />
      {anchor && (
        <Dialog open onOpenChange={(open) => !open && onClose()}>
          <DialogContent
            container={anchor.closest<HTMLElement>('[data-theme]')}
            aria-describedby={undefined}
            onCloseAutoFocus={restoreFocus}
            className="flex max-h-[calc(100dvh-2rem)] w-[min(48rem,calc(100vw-1rem))] max-w-none flex-col"
          >
            <DialogHeader
              title={query.isError ? t('rowUnavailable') : title || t('untitled')}
              className="shrink-0 pb-3"
            />
            <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 wrap-anywhere">
              {query.isError ? (
                gone ? null : (
                  <LoadError error={query.error} onRetry={query.refetch} />
                )
              ) : query.data === undefined ? (
                <ListLoading />
              ) : (
                children(query.data)
              )}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}
