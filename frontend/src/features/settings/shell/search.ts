import { useDeferredValue, useMemo } from 'react'
import { hasCapability, useInstance, useMe } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { useGoogleAccount } from '@/features/google/api'
import { useLinkingOn } from '@/features/linked/api'
import { useLineName, usePageName } from '../lines/names'
import {
  findLines,
  lineAccess,
  LINE_LIST,
  searchWords,
  SERVER_PAGES,
  workspacePages,
  YOU_PAGES,
} from '../lines/registry'
import type { LineDef, LineId, PageId, Viewer } from '../lines/registry'
import { useSettingsQuery } from './memory'

export interface SettingsSearch {
  /** What was typed, without spaces around; empty when nobody is searching. */
  query: string
  /** The lines found, by their page, in the order of the index. */
  found: Map<PageId, Set<LineId>>
  count: number
}

/** The settings that match what is typed: the person's, the workspace and project on screen, the server. */
export function useSettingsSearch(
  workspace: Workspace,
  project: Project | undefined,
): SettingsSearch {
  const query = useDeferredValue(useSettingsQuery()).trim()
  const instanceAdmin = Boolean(useMe().data?.user.is_instance_admin)
  const lineName = useLineName()
  const pageName = usePageName()
  // The Google account is a line only where the server offers it, or one is still connected.
  const offered = hasCapability(useInstance().data, 'google_sign_in')
  const connected = Boolean(useGoogleAccount(!offered).data?.connected)
  const google = offered || connected
  const linking = useLinkingOn()

  const lines = useMemo<LineDef[]>(() => {
    if (!searchWords(query).length) return []
    const viewer: Viewer = { workspace, project, instanceAdmin }
    const pages: PageId[] = [
      ...YOU_PAGES.map((page) => `you.${page}` as const),
      ...(project ? (['project.project'] as const) : []),
      ...workspacePages(workspace).map((page) => `ws.${page}` as const),
      ...(instanceAdmin ? SERVER_PAGES.map((page) => `server.${page}` as const) : []),
    ]
    return findLines(query, viewer, { line: lineName, page: pageName }, pages)
      .filter((line) => line.id !== 'you.google' || google)
      .filter((line) => line.pageId !== 'you.servers' || linking)
      .sort((a, b) => pages.indexOf(a.pageId) - pages.indexOf(b.pageId))
    // The names change with the language, and with it the whole tree renders again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, workspace, project, instanceAdmin, google, linking])

  return useMemo(() => {
    const found = new Map<PageId, Set<LineId>>()
    for (const line of lines) {
      const page = found.get(line.pageId) ?? new Set<LineId>()
      page.add(line.id)
      found.set(line.pageId, page)
    }
    return { query, found, count: lines.length }
  }, [lines, query])
}

/** Whether a page has any line this person sees. */
export function hasLines(page: PageId, viewer: Viewer): boolean {
  return LINE_LIST.some((line) => line.pageId === page && lineAccess(line, viewer) !== 'hidden')
}
