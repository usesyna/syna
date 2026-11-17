import { useQuery } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'

export type PageReferences = Schemas['PageReferences']
export type PageCitation = Schemas['PageCitation']
export type PageMentionRef = Schemas['PageMention']

/** What the person who inserted a reference already knows of it, until the server confirms. */
export interface KnownTarget {
  title: string
  kind?: string
  sourceType?: string
  icon?: string | null
}

export const referenceKeys = {
  page: (pageId: string) => ['pages', 'references', pageId] as const,
}

// The server finds new references a few seconds after the change is stored.
const FIRST_RETRY_MS = 1_500
const MAX_RETRIES = 8
// Picks up titles renamed and access changed elsewhere.
const REFRESH_MS = 60_000

interface ReferencesValue {
  pageId: string
  workspace: Workspace
  /** Editors learn how many readers of the page can follow a citation. */
  canEdit: boolean
  data: PageReferences | undefined
  /** What this person picked, shown until the server answers for everyone. */
  known: (id: string) => KnownTarget | undefined
  remember: (id: string, target: KnownTarget) => void
  /** A reference in the document that the server has not listed yet: ask again shortly. */
  expect: (id: string) => void
}

const ReferencesContext = createContext<ReferencesValue | null>(null)

export function usePageReferences(pageId: string) {
  return useQuery({
    queryKey: referenceKeys.page(pageId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/references', {
          params: { path: { page_id: pageId } },
        }),
      ),
    refetchInterval: REFRESH_MS,
    staleTime: 5_000,
  })
}

/** The references of a page, resolved for the current reader, for the chips in its text. */
export function PageReferencesProvider({
  pageId,
  workspace,
  canEdit,
  children,
}: {
  pageId: string
  workspace: Workspace
  canEdit: boolean
  children: ReactNode
}) {
  const query = usePageReferences(pageId)
  const [known, setKnown] = useState<Map<string, KnownTarget>>(() => new Map())
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const retries = useRef(0)
  const { refetch, data } = query

  const listed = useMemo(
    () =>
      new Set([
        ...(data?.citations.map((citation) => citation.item_id) ?? []),
        ...(data?.mentions.map((mention) => mention.page_id) ?? []),
      ]),
    [data],
  )

  const expect = useCallback(
    (id: string) => {
      if (listed.has(id) || timer.current || retries.current >= MAX_RETRIES) return
      const delay = FIRST_RETRY_MS * 1.5 ** retries.current
      retries.current += 1
      timer.current = setTimeout(() => {
        timer.current = undefined
        void refetch()
      }, delay)
    },
    [listed, refetch],
  )
  // Every reference found again: the next new one gets the full set of retries.
  useEffect(() => {
    retries.current = 0
  }, [listed])
  useEffect(() => () => clearTimeout(timer.current), [])

  const remember = useCallback((id: string, target: KnownTarget) => {
    setKnown((current) => new Map(current).set(id, target))
  }, [])

  const value = useMemo<ReferencesValue>(
    () => ({
      pageId,
      workspace,
      canEdit,
      data,
      known: (id) => known.get(id),
      remember,
      expect,
    }),
    [pageId, workspace, canEdit, data, known, remember, expect],
  )
  return <ReferencesContext.Provider value={value}>{children}</ReferencesContext.Provider>
}

export function useReferences(): ReferencesValue | null {
  return useContext(ReferencesContext)
}
