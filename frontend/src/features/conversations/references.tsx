import { useQueries } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api, isApiError, unwrap } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { PageMentionView } from '@/features/pages/editor/ReferenceChips'
import { ReferencesContext, useReferences } from '@/features/pages/editor/references'
import type {
  KnownTarget,
  PageCitation,
  PageMentionRef,
  PageWhiteboardRef,
  ReferencesValue,
} from '@/features/pages/editor/references'

/*
 * Pages and memories mentioned in messages, resolved for the person reading,
 * so that messages show the same chips as pages (features/pages/editor).
 */

export interface ReferenceTarget {
  type: 'page' | 'whiteboard' | 'memory'
  id: string
}

export function MessagePageMention({ pageId }: { pageId: string }) {
  const references = useReferences()
  const page = references?.data?.mentions.find((mention) => mention.page_id === pageId)
  return page?.state === 'available' ? <PageMentionView pageId={pageId} /> : null
}

const referenceKey = (target: ReferenceTarget) => ['messaging', 'reference', target.type, target.id]

type RelatedItem = PageCitation['item']

const NO_ITEM: Omit<RelatedItem, 'state'> = {
  changed: null,
  excerpt: null,
  from_scan: null,
  id: null,
  item_type: null,
  kind: null,
  level_rank: null,
  origin: null,
  project_id: null,
  source_type: null,
  title: null,
  url: null,
  verified: null,
}

const unavailableItem = (itemId: string, state: 'restricted' | 'removed'): PageCitation => ({
  item_id: itemId,
  item: { ...NO_ITEM, state },
  page_id: null,
  whiteboard_id: null,
  readers: null,
})

const unavailablePage = (pageId: string, state: 'restricted' | 'removed'): PageMentionRef => ({
  page_id: pageId,
  state,
  icon: null,
  kind: null,
  level_rank: null,
  project_id: null,
  title: null,
})

async function resolveMemory(itemId: string): Promise<PageCitation> {
  try {
    const item = await unwrap(
      api.GET('/api/v1/memory/items/{item_id}', { params: { path: { item_id: itemId } } }),
    )
    if (item.trashed_at) return unavailableItem(itemId, 'removed')
    const mirrorsBoard = item.kind === 'page' && item.source_type === 'whiteboard'
    const pageId = item.kind === 'page' && !mirrorsBoard ? item.metadata?.page_id : undefined
    return {
      item_id: itemId,
      page_id: typeof pageId === 'string' ? pageId : null,
      whiteboard_id: mirrorsBoard ? item.external_id : null,
      readers: null,
      item: {
        ...NO_ITEM,
        state: 'available',
        id: item.id,
        kind: item.kind,
        project_id: item.project_id,
        level_rank: item.level_rank,
        source_type: item.source_type,
        item_type: item.item_type,
        title: item.title,
        excerpt: item.excerpt,
        url: item.url,
        origin: item.origin,
        verified: item.verified,
      },
    }
  } catch (error) {
    if (isApiError(error, 404) || isApiError(error, 403)) {
      return unavailableItem(itemId, 'restricted')
    }
    throw error
  }
}

async function resolvePage(pageId: string): Promise<PageMentionRef> {
  try {
    const page = await unwrap(
      api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: pageId } } }),
    )
    if (page.trashed_at) return unavailablePage(pageId, 'removed')
    return {
      page_id: pageId,
      state: 'available',
      project_id: page.project_id,
      kind: page.kind,
      title: page.title,
      icon: page.icon,
      level_rank: page.level_rank,
    }
  } catch (error) {
    if (isApiError(error, 404) || isApiError(error, 403)) {
      return unavailablePage(pageId, 'restricted')
    }
    throw error
  }
}

const unavailableBoard = (
  whiteboardId: string,
  state: 'restricted' | 'removed',
): PageWhiteboardRef => ({
  whiteboard_id: whiteboardId,
  state,
  has_preview: null,
  level_rank: null,
  project_id: null,
  title: null,
  icon: null,
  version: null,
})

async function resolveWhiteboard(whiteboardId: string): Promise<PageWhiteboardRef> {
  try {
    const board = await unwrap(
      api.GET('/api/v1/whiteboards/{whiteboard_id}', {
        params: { path: { whiteboard_id: whiteboardId } },
      }),
    )
    if (board.trashed_at) return unavailableBoard(whiteboardId, 'removed')
    return {
      whiteboard_id: whiteboardId,
      state: 'available',
      has_preview: board.has_preview,
      level_rank: board.level_rank,
      project_id: board.project_id,
      title: board.title,
      icon: board.icon,
      version: board.version,
    }
  } catch (error) {
    if (isApiError(error, 404) || isApiError(error, 403)) {
      return unavailableBoard(whiteboardId, 'restricted')
    }
    throw error
  }
}

/** Resolves the pages and memories of the messages below, for their chips. */
export function MessageReferencesProvider({
  workspace,
  targets,
  children,
}: {
  workspace: Workspace
  targets: ReferenceTarget[]
  children: ReactNode
}) {
  const [known, setKnown] = useState<Map<string, KnownTarget>>(() => new Map())
  const [extra, setExtra] = useState<ReferenceTarget[]>([])
  const all = useMemo(() => {
    const seen = new Map<string, ReferenceTarget>()
    for (const target of [...targets, ...extra]) seen.set(`${target.type}:${target.id}`, target)
    return [...seen.values()]
  }, [targets, extra])

  const data = useQueries({
    queries: all.map((target) => ({
      queryKey: referenceKey(target),
      queryFn: () =>
        target.type === 'memory'
          ? resolveMemory(target.id)
          : target.type === 'whiteboard'
            ? resolveWhiteboard(target.id)
            : resolvePage(target.id),
      staleTime: 60_000,
    })),
    combine: (results) => {
      const citations: PageCitation[] = []
      const mentions: PageMentionRef[] = []
      const whiteboards: PageWhiteboardRef[] = []
      for (const result of results) {
        if (!result.data) continue
        if ('item_id' in result.data) citations.push(result.data)
        else if ('whiteboard_id' in result.data) whiteboards.push(result.data)
        else mentions.push(result.data)
      }
      return { citations, mentions, page_readers: null, whiteboards }
    },
  })

  const remember = useCallback((id: string, target: KnownTarget) => {
    setKnown((current) => new Map(current).set(id, target))
    const type =
      target.kind === 'whiteboard'
        ? 'whiteboard'
        : target.kind === 'page' || target.kind === undefined
          ? 'page'
          : 'memory'
    setExtra((current) => [...current, { type, id }])
  }, [])

  const value = useMemo<ReferencesValue>(
    () => ({
      pageId: '',
      workspace,
      canEdit: false,
      data,
      known: (id) => known.get(id),
      remember,
      expect: () => {},
    }),
    [workspace, data, known, remember],
  )
  return <ReferencesContext.Provider value={value}>{children}</ReferencesContext.Provider>
}

/** The pages and memories a set of messages refer to. */
export function targetsOf(
  messages: { mentions: { type: string; id?: string | null }[] }[],
): ReferenceTarget[] {
  const found: ReferenceTarget[] = []
  for (const message of messages) {
    for (const mention of message.mentions) {
      if (
        (mention.type === 'page' || mention.type === 'whiteboard' || mention.type === 'memory') &&
        mention.id
      ) {
        found.push({ type: mention.type, id: mention.id })
      }
    }
  }
  return found
}
