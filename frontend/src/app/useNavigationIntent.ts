import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { matchPath } from 'react-router'
import { databaseQueryOptions } from '@/features/databases/api'
import { pageQueryOptions } from '@/features/pages/api'

const INTENT_MS = 120
const PAGE_PATH = '/w/:workspace/p/:project/pages/:pageId'

/** Sidebar links and links in server-scoped lists can warm their route and data. */
export function useNavigationIntent(preloadRoute: (pathname: string) => void) {
  const client = useQueryClient()
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let pending: HTMLAnchorElement | null = null

    function cancel() {
      clearTimeout(timer)
      pending = null
    }

    function schedule(event: Event) {
      if (event instanceof PointerEvent && event.pointerType === 'touch') return
      const target = event.target
      if (!(target instanceof Element)) return
      const link = target.closest<HTMLAnchorElement>('a[href]')
      if (!link || link === pending || !link.closest('[data-navigation-intent]')) return
      const { origin, pathname } = link
      if (origin !== window.location.origin || pathname === window.location.pathname) return
      cancel()
      pending = link
      timer = setTimeout(() => {
        pending = null
        if (!link.isConnected || link.closest('[inert]')) return
        preloadRoute(pathname)
        const pageId = matchPath(PAGE_PATH, pathname)?.params.pageId
        if (!pageId) return
        const options = pageQueryOptions(pageId)
        void client.fetchQuery(options).then(
          (page) => {
            // Paint from the warm cache and revalidate when the route uses it.
            void client.invalidateQueries({ queryKey: options.queryKey, exact: true })
            if (page.kind === 'database' && !page.trashed_at) {
              const database = databaseQueryOptions(page.id)
              void client
                .prefetchQuery(database)
                .then(() => client.invalidateQueries({ queryKey: database.queryKey, exact: true }))
            }
          },
          () => {},
        )
      }, INTENT_MS)
    }

    function leave(event: PointerEvent | FocusEvent) {
      if (!pending || !(event.target instanceof Node) || !pending.contains(event.target)) return
      if (!(event.relatedTarget instanceof Node) || !pending.contains(event.relatedTarget)) cancel()
    }

    document.addEventListener('pointerover', schedule)
    document.addEventListener('pointerout', leave)
    document.addEventListener('focusin', schedule)
    document.addEventListener('focusout', leave)
    document.addEventListener('click', cancel, true)
    return () => {
      cancel()
      document.removeEventListener('pointerover', schedule)
      document.removeEventListener('pointerout', leave)
      document.removeEventListener('focusin', schedule)
      document.removeEventListener('focusout', leave)
      document.removeEventListener('click', cancel, true)
    }
  }, [client, preloadRoute])
}
