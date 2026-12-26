import { settingsPaths } from '@/lib/paths'
import type { AdminSection, SettingsSection, YouSection } from '@/lib/paths'
import { SERVER_PAGES, WORKSPACE_PAGES, YOU_PAGES } from '../lines/registry'
import type { PageId } from '../lines/registry'

/*
 * Where an address of Settings points, and where the addresses of before lead. Pure, so the
 * rules are tested without rendering anything.
 */

export type SettingsPlace =
  /** The index: a page of its own on a phone. */
  | { scope: 'root' }
  /** The index with the choice of the workspace open. */
  | { scope: 'spaces' }
  /** Deleted workspaces and projects. */
  | { scope: 'trash' }
  | { scope: 'page'; page: PageId; workspace?: string; project?: string }

/** The place a pathname of Settings points to, or null outside Settings or for an unknown one. */
export function settingsPlace(pathname: string): SettingsPlace | null {
  const parts = pathname.replace(/\/+$/, '').split('/').slice(1).map(decodeURIComponent)
  if (parts[0] !== 'settings') return null
  const [, area, a, b, c] = parts
  if (area === undefined) return { scope: 'root' }
  if (area === 'trash' && a === undefined) return { scope: 'trash' }
  if (area === 'you') {
    const section = (a ?? 'profile') as YouSection
    if (!YOU_PAGES.includes(section)) return null
    // The guided setup of an agent opens over the page of the apps.
    if (b !== undefined && !(section === 'tokens' && b === 'connect' && c === undefined))
      return null
    return { scope: 'page', page: `you.${section}` }
  }
  if (area === 'server') {
    const section = (a ?? 'users') as AdminSection
    if (!SERVER_PAGES.includes(section) || b !== undefined) return null
    return { scope: 'page', page: `server.${section}` }
  }
  if (area === 'w') {
    if (a === undefined) return { scope: 'spaces' }
    if (b === 'p' && c !== undefined && parts.length === 5) {
      return { scope: 'page', page: 'project.project', workspace: a, project: c }
    }
    const section = (b ?? 'general') as SettingsSection
    if (!WORKSPACE_PAGES.includes(section)) return null
    // Deleting a workspace asks over its general settings,
    // and an agent of the workspace has a page of its own.
    const inside = (section === 'general' && c === 'delete') || (section === 'agents' && c)
    if (c !== undefined && !(inside && parts.length === 5)) return null
    return { scope: 'page', page: `ws.${section}`, workspace: a }
  }
  return null
}

/** The workspace a place belongs to, if any. */
export function placeWorkspace(place: SettingsPlace | null): string | undefined {
  return place?.scope === 'page' ? place.workspace : undefined
}

const YOU_MOVED: Record<string, string> = {
  appearance: settingsPaths.you('profile', 'you.theme'),
  capture: settingsPaths.you('tokens', 'you.bookmarklet'),
}
const SERVER_MOVED: Record<string, string> = {
  'sign-in': settingsPaths.server('users', 'server.sso'),
  ask: settingsPaths.server('agents', 'server.ask'),
  feedback: settingsPaths.server('agents', 'server.reports'),
  workspaces: settingsPaths.server('sources', 'server.deletedWorkspaces'),
  usage: settingsPaths.server('status', 'server.cost'),
  activity: settingsPaths.server('status', 'server.log'),
}
const WORKSPACE_MOVED: Record<string, [SettingsSection, string]> = {
  pages: ['general', 'ws.width'],
  projects: ['general', 'ws.templates'],
  levels: ['people', 'ws.levels'],
  emoji: ['calls', 'ws.emoji'],
  groups: ['calls', 'ws.groups'],
  bots: ['calls', 'ws.bots'],
  data: ['sharing', 'ws.export'],
}

/** Where a page that became a line of another one is now, or null for a page that is still one. */
export function movedPage(pathname: string): string | null {
  const [, root, area, a, b, more] = pathname.replace(/\/+$/, '').split('/')
  if (root !== 'settings' || a === undefined) return null
  if (area === 'you' && b === undefined) return YOU_MOVED[a] ?? null
  if (area === 'server' && b === undefined) return SERVER_MOVED[a] ?? null
  if (area === 'w' && b !== undefined && more === undefined) {
    if (b === 'access') return `${settingsPaths.workspace(a, 'people')}?view=projects`
    const moved = WORKSPACE_MOVED[b]
    return moved ? settingsPaths.workspace(a, ...moved) : null
  }
  return null
}

/** Adds the query of an address to where it leads now. */
export function withQuery(path: string, query: string): string {
  const search = query.startsWith('?') ? query.slice(1) : query
  return search ? `${path}${path.includes('?') ? '&' : '?'}${search}` : path
}

/**
 * Where ⌘, leads from outside Settings: a project's settings from inside the project,
 * otherwise `fallback` (the page of Settings used last).
 */
export function shortcutTarget(pathname: string, fallback: string): string {
  const project = /^\/w\/([^/]+)\/p\/([^/]+)(?:\/|$)/.exec(pathname)
  if (project) return settingsPaths.project(project[1]!, project[2]!)
  return fallback
}
