import { GripVertical } from 'lucide-react'
import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { LoadError } from '@/components/LoadError'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { useBookmarklet } from './api'

/** A link to drag to the bookmarks bar: clicking it on any page opens the capture window. */
export function Bookmarklet() {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const bookmarklet = useBookmarklet()
  const source = bookmarklet.data?.source
  // React refuses javascript: addresses as an href, which is all a bookmarklet is.
  const attach = useCallback(
    (node: HTMLAnchorElement | null) => {
      if (node && source) node.setAttribute('href', source)
    },
    [source],
  )
  if (bookmarklet.isError) {
    return (
      <LoadError
        error={bookmarklet.error}
        onRetry={() => void bookmarklet.refetch()}
        className="p-0 sm:p-0"
      />
    )
  }
  if (!source) return <Skeleton className="h-(--control-md) w-44" />
  return (
    <a
      ref={attach}
      draggable
      onClick={(event) => {
        event.preventDefault()
        notify({ title: t('youApps.bookmarklet.pressed') })
      }}
      className="inline-flex h-(--control-md) cursor-grab max-[760px]:h-11 items-center gap-1.5 rounded-sm border border-dashed border-border-control bg-raised px-3 text-sm font-semibold text-fg shadow-control focus-visible:shadow-focus focus-visible:outline-none active:cursor-grabbing"
    >
      <GripVertical aria-hidden className="size-3.5 text-fg-subtle" />
      {t('youApps.bookmarklet.name')}
    </a>
  )
}
