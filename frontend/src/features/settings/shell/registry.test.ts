import { describe, expect, it } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import {
  findLines,
  hiddenCount,
  lineAccess,
  LINE_LIST,
  lineDef,
  pageClosed,
  SERVER_PAGES,
  WORKSPACE_PAGES,
  workspacePages,
  YOU_PAGES,
} from '../lines/registry'
import type { LineId, PageId, Viewer } from '../lines/registry'
import { movedPage, settingsPlace, shortcutTarget, withQuery } from './registry'

function viewer(
  role: Workspace['role'],
  {
    kind = 'company',
    project,
    instanceAdmin = false,
    duties = [],
  }: {
    kind?: Workspace['kind']
    project?: Project['role']
    instanceAdmin?: boolean
    duties?: Workspace['duties']
  } = {},
): Viewer {
  return { workspace: { role, kind, duties }, project: project && { role: project }, instanceAdmin }
}
const access = (id: LineId, who: Viewer) => lineAccess(lineDef(id), who)

describe('the lines of Settings', () => {
  it('have one id each, on a page that exists', () => {
    expect(new Set(LINE_LIST.map((line) => line.id)).size).toBe(LINE_LIST.length)
    const pages = new Set<PageId>([
      ...YOU_PAGES.map((page) => `you.${page}` as const),
      ...WORKSPACE_PAGES.map((page) => `ws.${page}` as const),
      ...SERVER_PAGES.map((page) => `server.${page}` as const),
      'project.project',
    ])
    for (const line of LINE_LIST) expect(pages).toContain(line.pageId)
    // The log of a workspace is one list, without settings of its own.
    const without = [...pages].filter((page) => !LINE_LIST.some((line) => line.pageId === page))
    expect(without).toEqual(['ws.activity'])
  })

  it('let the people who manage a workspace change it, and only its owner delete it', () => {
    for (const line of LINE_LIST.filter(
      (item) => item.id.startsWith('ws.') && !item.owner && !item.personal,
    )) {
      expect(lineAccess(line, viewer('owner'))).toBe('edit')
      expect(lineAccess(line, viewer('admin'))).toBe('edit')
    }
    expect(access('ws.delete', viewer('owner'))).toBe('edit')
    expect(access('ws.delete', viewer('admin'))).toBe('hidden')
  })

  it('show a member the rules that apply to them, and count the others', () => {
    const editor = viewer('editor')
    expect(access('ws.name', editor)).toBe('read')
    expect(access('ws.export', editor)).toBe('hidden')
    expect(hiddenCount('ws.general', editor)).toBeGreaterThan(0)
    expect(hiddenCount('ws.general', viewer('guest'))).toBe(0)
  })

  it('leave out of a personal workspace what is about other people', () => {
    const mine = viewer('owner', { kind: 'personal' })
    expect(access('ws.people', mine)).toBe('hidden')
    expect(access('project.visibility', mine)).toBe('hidden')
    expect(access('project.name', mine)).toBe('edit')
    expect(workspacePages(mine.workspace)).not.toContain('people')
  })

  it('let who manages a project change it, but not what belongs to the workspace', () => {
    const manager = viewer('editor', { project: 'admin' })
    expect(access('project.visibility', manager)).toBe('edit')
    expect(access('project.default', manager)).toBe('hidden')
    expect(access('project.move', manager)).toBe('hidden')
    expect(access('project.visibility', viewer('editor', { project: 'editor' }))).toBe('read')
    expect(access('project.guide', viewer('editor', { project: 'editor' }))).toBe('hidden')
  })

  it('show the server only to who runs it', () => {
    expect(access('server.palette', viewer('owner'))).toBe('hidden')
    expect(access('server.palette', viewer('editor', { instanceAdmin: true }))).toBe('edit')
  })

  it('let who has a duty change what it is about and nothing else', () => {
    const people = viewer('editor', { duties: ['people'] })
    expect(access('ws.invite', people)).toBe('edit')
    expect(access('ws.publicPages', people)).toBe('hidden')
    expect(access('ws.mayPublish', people)).toBe('read')
    expect(access('ws.name', people)).toBe('read')
    const security = viewer('viewer', { duties: ['security'] })
    expect(pageClosed(security.workspace, 'activity')).toBe(false)
    expect(access('ws.publicPages', security)).toBe('edit')
    expect(access('ws.people', security)).not.toBe('edit')
  })

  it('close to members the pages with nothing for them', () => {
    expect(pageClosed(viewer('editor').workspace, 'activity')).toBe(true)
    expect(pageClosed(viewer('editor').workspace, 'people')).toBe(false)
    expect(pageClosed(viewer('admin').workspace, 'activity')).toBe(false)
    expect(workspacePages(viewer('guest').workspace)).toEqual(['general'])
  })
})

describe('the search of Settings', () => {
  const names = { line: (id: LineId) => id, page: () => '' }
  const pages: PageId[] = ['you.profile', 'you.security', 'ws.people', 'ws.general']
  const found = (query: string, who = viewer('owner')) =>
    findLines(query, who, names, pages).map((line) => line.id)

  it('finds a line in both languages, without accents and with the word half typed', () => {
    expect(found('dark')).toContain('you.theme')
    expect(found('scuro')).toContain('you.theme')
    expect(found('PASSW')).toContain('you.password')
    expect(found('nothing like this')).toEqual([])
    expect(found('')).toEqual([])
  })

  it('never finds what the person cannot see', () => {
    expect(found('ws.delete')).toEqual(['ws.delete'])
    expect(found('ws.delete', viewer('admin'))).toEqual([])
  })
})

describe('the addresses of Settings', () => {
  it('reads every place', () => {
    expect(settingsPlace('/settings')).toEqual({ scope: 'root' })
    expect(settingsPlace('/settings/w')).toEqual({ scope: 'spaces' })
    expect(settingsPlace('/settings/trash')).toEqual({ scope: 'trash' })
    expect(settingsPlace('/settings/you/tokens/connect')).toEqual({
      scope: 'page',
      page: 'you.tokens',
    })
    expect(settingsPlace('/settings/w/acme')).toEqual({
      scope: 'page',
      page: 'ws.general',
      workspace: 'acme',
    })
    expect(settingsPlace('/settings/w/acme/general/delete')).toEqual({
      scope: 'page',
      page: 'ws.general',
      workspace: 'acme',
    })
    expect(settingsPlace('/settings/w/acme/p/atlas')).toEqual({
      scope: 'page',
      page: 'project.project',
      workspace: 'acme',
      project: 'atlas',
    })
    expect(settingsPlace('/settings/server/agents')).toEqual({
      scope: 'page',
      page: 'server.agents',
    })
  })

  it('knows no other', () => {
    for (const address of [
      '/w/acme/settings',
      '/settings/you/nothing',
      '/settings/you/profile/more',
      '/settings/w/acme/nothing',
      '/settings/w/acme/people/delete',
      '/settings/server/nothing',
    ])
      expect(settingsPlace(address)).toBeNull()
  })

  it('leads the pages that became a line to it, keeping the query', () => {
    expect(movedPage('/settings/you/appearance')).toBe('/settings/you/profile?open=you.theme')
    expect(movedPage('/settings/w/acme/levels')).toBe('/settings/w/acme/people?open=ws.levels')
    expect(movedPage('/settings/w/acme/access')).toBe('/settings/w/acme/people?view=projects')
    expect(movedPage('/settings/server/usage')).toBe('/settings/server/status?open=server.cost')
    expect(movedPage('/settings/w/acme/people')).toBeNull()
    expect(withQuery('/settings/a?open=b', '?c=d')).toBe('/settings/a?open=b&c=d')
    // Every old address leads to a page and a line that exist.
    for (const old of [
      ...['appearance', 'capture'].map((page) => `/settings/you/${page}`),
      ...['pages', 'projects', 'levels', 'emoji', 'groups', 'bots', 'data'].map(
        (page) => `/settings/w/acme/${page}`,
      ),
      ...['sign-in', 'ask', 'feedback', 'workspaces', 'usage', 'activity'].map(
        (page) => `/settings/server/${page}`,
      ),
    ]) {
      const [path, query] = movedPage(old)!.split('?')
      const place = settingsPlace(path!)
      const line = new URLSearchParams(query).get('open') as LineId
      expect(place).toEqual(expect.objectContaining({ page: lineDef(line).pageId }))
    }
  })

  it('opens the settings of the project the shortcut is pressed in, otherwise the fallback', () => {
    expect(shortcutTarget('/w/acme/p/atlas/memories', '/x')).toBe('/settings/w/acme/p/atlas')
    expect(shortcutTarget('/w/acme/ask', '/settings/you/profile')).toBe('/settings/you/profile')
  })
})
