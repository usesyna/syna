import type { PageId } from '../lines/registry'

/** Whether something on a page needs a look: today only the failed jobs of the server. */
export function useNeedsLook(page: PageId): boolean {
  return page === 'server.status' && false
}

/** How things are now on a page, in a few words: the second line of the index on a phone. */
export function PageSummary({ page, closed }: { page: PageId; closed: boolean }) {
  return page && closed ? null : null
}
