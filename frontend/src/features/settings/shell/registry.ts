import type { Project, Workspace } from '@/api/hooks'
import { isAdminRole } from '@/api/hooks'
import { settingsPaths } from '@/lib/paths'
import type { AdminSection, WorkspaceSection, YouSection } from '@/lib/paths'

/*
 * The settings, one registry for the navigation and the search: what each page is called,
 * who it applies to, where it lives and who may change it. Pure, so the rules are tested
 * without rendering anything.
 */

/** Who a setting applies to: the person, the people of a workspace, a project, the server. */
export type Scope = 'you' | 'workspace' | 'project' | 'server'

/** What a person may do with a page: change it, read it, only see who decides, or nothing. */
export type Access = 'edit' | 'read' | 'locked' | 'hidden'

export const YOU_SECTIONS: YouSection[] = [
  'profile',
  'appearance',
  'notifications',
  'security',
  'tokens',
  'capture',
]

export const WORKSPACE_SECTIONS: WorkspaceSection[] = [
  'general',
  'people',
  'access',
  'levels',
  'models',
  'pages',
  'sharing',
  'data',
  'calls',
  'emoji',
  'groups',
  'bots',
  'activity',
]

/** A personal workspace has no people, roles or levels to manage, nor conversations. */
const PERSONAL_SECTIONS: WorkspaceSection[] = ['general', 'models', 'pages', 'sharing', 'data']

/** What a member who manages nothing reads: the rules that apply to them. */
const READ_BY_MEMBERS: WorkspaceSection[] = [
  'general',
  'levels',
  'models',
  'calls',
  'pages',
  'groups',
]
/** What every member uses as it is: the people they work with, the groups they mention,
 * the emoji they may add. */
const OPEN_TO_MEMBERS: WorkspaceSection[] = ['people', 'emoji', 'groups']

export const SERVER_SECTIONS: AdminSection[] = [
  'users',
  'sign-in',
  'appearance',
  'ask',
  'agents',
  'sources',
  'workspaces',
  'status',
  'usage',
  'activity',
  'feedback',
]

type WorkspaceRole = Pick<Workspace, 'kind' | 'role'>

/** The sections of a workspace shown to this person, in order. */
export function workspaceSections(workspace: WorkspaceRole): WorkspaceSection[] {
  const all = workspace.kind === 'personal' ? PERSONAL_SECTIONS : WORKSPACE_SECTIONS
  return all.filter((section) => workspaceAccess(workspace, section) !== 'hidden')
}

/**
 * What this person may do with a section of a workspace's settings. Owners and admins change
 * everything; the other members read the rules that apply to them and see the rest locked, with
 * who decides; a guest sees only who decides the workspace's rules.
 */
export function workspaceAccess(workspace: WorkspaceRole, section: WorkspaceSection): Access {
  if (workspace.kind === 'personal') return PERSONAL_SECTIONS.includes(section) ? 'edit' : 'hidden'
  if (isAdminRole(workspace.role)) return 'edit'
  if (workspace.role === 'guest') return section === 'general' ? 'locked' : 'hidden'
  if (OPEN_TO_MEMBERS.includes(section)) return 'edit'
  if (READ_BY_MEMBERS.includes(section)) return 'read'
  return 'locked'
}

/** Guests do not get a project list in Settings. */
export function showsProjects(workspace: WorkspaceRole): boolean {
  return workspace.role !== 'guest'
}

/** The people who manage a project change its settings; everyone else who opens it reads them. */
export function projectAccess(project: Pick<Project, 'role'>): 'edit' | 'read' {
  return isAdminRole(project.role) ? 'edit' : 'read'
}

export function serverAccess(instanceAdmin: boolean): Access {
  return instanceAdmin ? 'edit' : 'hidden'
}

// --- Where a settings address points -----------------------------------------

export type SettingsPlace =
  | { scope: 'you'; section: YouSection; connect?: boolean }
  | { scope: 'workspace'; workspace: string; section: WorkspaceSection; deleting?: boolean }
  | { scope: 'project'; workspace: string; project: string }
  | { scope: 'server'; section: AdminSection }
  /** The index: the grouped list on a phone. */
  | { scope: 'root' }
  /** Every workspace, to pick one. */
  | { scope: 'spaces' }
  | { scope: 'trash' }
  /** Every project of a workspace. */
  | { scope: 'projects'; workspace: string }

/** The place a pathname of Settings points to, or null outside Settings or for an unknown one. */
export function settingsPlace(pathname: string): SettingsPlace | null {
  const parts = pathname.replace(/\/+$/, '').split('/').slice(1).map(decodeURIComponent)
  if (parts[0] !== 'settings') return null
  const [, area, a, b, c] = parts
  if (area === undefined) return { scope: 'root' }
  if (area === 'trash' && a === undefined) return { scope: 'trash' }
  if (area === 'you') {
    const section = (a ?? 'profile') as YouSection
    if (!YOU_SECTIONS.includes(section)) return null
    if (b === 'connect' && section === 'tokens' && c === undefined) {
      return { scope: 'you', section, connect: true }
    }
    return b === undefined ? { scope: 'you', section } : null
  }
  if (area === 'server') {
    const section = (a ?? 'users') as AdminSection
    return SERVER_SECTIONS.includes(section) && b === undefined
      ? { scope: 'server', section }
      : null
  }
  if (area === 'w') {
    if (a === undefined) return { scope: 'spaces' }
    if (b === undefined) return { scope: 'workspace', workspace: a, section: 'general' }
    if (b === 'general' && c === 'delete' && parts.length === 5) {
      return { scope: 'workspace', workspace: a, section: 'general', deleting: true }
    }
    if (b === 'projects' && c === undefined) return { scope: 'projects', workspace: a }
    if (b === 'p' && c !== undefined && parts.length === 5) {
      return { scope: 'project', workspace: a, project: c }
    }
    const section = b as WorkspaceSection
    if (WORKSPACE_SECTIONS.includes(section) && c === undefined) {
      return { scope: 'workspace', workspace: a, section }
    }
  }
  return null
}

/** The workspace a place belongs to, if any. */
export function placeWorkspace(place: SettingsPlace | null): string | undefined {
  return place && 'workspace' in place ? place.workspace : undefined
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

// --- Search ------------------------------------------------------------------

/** A setting worth finding by itself, inside a page, with the words that lead to it. */
interface RowDef {
  id: string
  keywords: string
  /** Found only where Google is offered to the person (`SearchInput.google`). */
  google?: true
}

interface PageDef {
  keywords: string
  rows?: RowDef[]
}

/*
 * Words that find a page or a setting in it, in English and Italian. They are matched, never
 * shown: the labels come from the translations.
 */
const YOU_PAGES: Record<YouSection, PageDef> = {
  profile: {
    keywords: 'name photo avatar email meeting link nome foto riunione',
    rows: [
      { id: 'meetingLink', keywords: 'call meeting zoom meet link chiamata riunione' },
      { id: 'googleAccount', keywords: 'google account meet connect collega', google: true },
      {
        id: 'personalMemory',
        keywords: 'memory remember ask about me memoria ricorda ricordi chiedi di me',
      },
    ],
  },
  appearance: {
    keywords:
      'appearance theme dark light mode text size zoom language transparency glass aspetto tema scuro chiaro testo dimensione lingua trasparenza vetro',
    rows: [
      { id: 'theme', keywords: 'theme dark light night tema scuro chiaro notte' },
      { id: 'textSize', keywords: 'text size zoom bigger larger testo dimensione grande zoom' },
      { id: 'transparency', keywords: 'transparency glass blur trasparenza vetro sfocatura' },
      { id: 'language', keywords: 'language english italian lingua inglese italiano' },
    ],
  },
  notifications: {
    keywords:
      'notifications email push quiet hours pause conversations channels notifiche silenzio pausa conversazioni canali',
    rows: [
      { id: 'email', keywords: 'email mail posta' },
      { id: 'push', keywords: 'push phone device telefono dispositivo' },
      { id: 'quiet', keywords: 'quiet hours night do not disturb silenzio notte non disturbare' },
      { id: 'conversations', keywords: 'conversation channel mute canale conversazione' },
    ],
  },
  security: {
    keywords:
      'security password two-step 2fa passkey sessions devices sicurezza due passaggi sessioni dispositivi',
    rows: [
      { id: 'password', keywords: 'password' },
      { id: 'twoStep', keywords: 'two-step 2fa code authenticator due passaggi codice' },
      { id: 'passkeys', keywords: 'passkey face id fingerprint impronta' },
    ],
  },
  tokens: {
    keywords: 'token access agent mcp claude api assistant accesso agente assistente collega',
    rows: [{ id: 'connectAgent', keywords: 'connect agent mcp claude code cursor collega agente' }],
  },
  capture: { keywords: 'capture bookmarklet inbox cattura catture preferiti' },
}

const WORKSPACE_PAGES: Record<WorkspaceSection, PageDef> = {
  general: {
    keywords: 'name icon workspace rules two-step notifications nome icona spazio regole',
    rows: [
      {
        id: 'twoStepRequired',
        keywords: 'two-step 2fa required security due passaggi obbligatoria',
      },
      {
        id: 'outsideText',
        keywords: 'email push text preview summary notifications testo anteprima riepilogo',
      },
    ],
  },
  people: {
    keywords: 'people members invite role guests persone membri invita ruolo ospiti',
    rows: [{ id: 'invite', keywords: 'invite new member add person email invita aggiungi' }],
  },
  access: { keywords: 'access overview who sees what permissions accessi chi vede cosa permessi' },
  levels: {
    keywords: 'levels confidentiality public internal restricted confidential livelli riservatezza',
  },
  models: {
    keywords:
      'models ai llm provider ceiling external processing usage cost tokens modelli fornitore limite consumi costi',
    rows: [
      {
        id: 'ceiling',
        keywords: 'ceiling external processing privacy limit limite elaborazione esterna',
      },
    ],
  },
  pages: {
    keywords: 'page display width subpages backlinks pagine larghezza sottopagine collegamenti',
  },
  sharing: { keywords: 'sharing public link web publish condivisione pubblico pubblicare' },
  data: { keywords: 'data trash export backup dati cestino esporta' },
  calls: { keywords: 'calls video meetings meet jitsi chiamate riunioni' },
  emoji: { keywords: 'emoji reactions custom reazioni' },
  groups: { keywords: 'groups mention people team gruppi menzioni persone' },
  bots: { keywords: 'bots webhook integrations bot integrazioni' },
  activity: { keywords: 'activity audit log history attività registro' },
}

const PROJECT_KEYWORDS =
  'project name icon starting level review facts page display width subpages backlinks agent guide progetto nome icona livello revisione fatti pagine larghezza sottopagine collegamenti guida agenti'
const PROJECT_PEOPLE_KEYWORDS = 'visibility private members visibilità privato membri'

const SERVER_PAGES: Record<AdminSection, PageDef> = {
  users: { keywords: 'users accounts deactivate admin utenti account disattiva amministratore' },
  'sign-in': { keywords: 'sso single sign-on oidc okta google login accesso unico' },
  appearance: {
    keywords: 'palette colour color font typeface pine indigo colore carattere',
    rows: [
      { id: 'palette', keywords: 'palette colour color pine indigo slate plum ochre brick colore' },
      { id: 'font', keywords: 'font typeface inter fraunces carattere' },
    ],
  },
  ask: {
    keywords: 'ask syna agent mode tools assistant chiedi modalità agente strumenti',
    rows: [{ id: 'agentMode', keywords: 'agent mode tools modalità agente strumenti' }],
  },
  agents: {
    keywords: 'agent guide mcp instructions conventions guida agenti istruzioni convenzioni',
  },
  sources: {
    keywords:
      'instance sources connections routing rules sort fonti istanza collegamenti regole smistare',
  },
  status: { keywords: 'status health worker queue backup storage stato salute coda' },
  usage: { keywords: 'usage cost tokens workspaces consumi costi' },
  workspaces: { keywords: 'workspaces trash restore spazi cestino ripristina' },
  activity: { keywords: 'activity audit log server registro attività' },
  feedback: { keywords: 'feedback agents mcp agenti' },
}

/** One thing the search finds: a page, or a setting inside one. */
export interface SearchEntry {
  key: string
  scope: Scope
  /** What is shown: the name of the setting or of the page. */
  label: string
  /** The page it is on, after the place: "Acme › Levels". */
  path: string
  href: string
  workspace?: Workspace
  project?: Project
  /** The section, for its icon; a project's settings have none. */
  section?: string
  editable: boolean
  page: boolean
  /** Normalised text the words must all be found in. */
  haystack: string
  /** Normalised text of the setting itself, without its page and place. */
  own: string
}

/** Names the search shows, in the language of the person. */
export interface SearchNames {
  you: (section: YouSection) => string
  workspace: (section: WorkspaceSection) => string
  server: (section: AdminSection) => string
  row: (id: string) => string
  /** The label of a project's settings, such as "Settings of Atlas". */
  project: (name: string) => string
  /** The groups: "You", "Server", "Projects". */
  group: (scope: 'you' | 'server' | 'projects') => string
  workspaceName: (workspace: Workspace) => string
}

export interface SearchInput {
  workspaces: Workspace[]
  /** The projects of each workspace by its id, where they are known. */
  projects: Record<string, Project[] | undefined>
  instanceAdmin: boolean
  /**
   * Whether the profile shows the Google account: the server offers Google sign-in, or the
   * person still has an account connected.
   */
  google?: boolean
  names: SearchNames
}

/** Lower case, without accents or markup, for matching. */
export function normalise(text: string): string {
  return text.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')
}

/** Every page and setting the person may find, in every workspace and project they reach. */
export function searchIndex({
  workspaces,
  projects,
  instanceAdmin,
  google = false,
  names,
}: SearchInput) {
  const entries: SearchEntry[] = []
  const add = (
    base: Omit<SearchEntry, 'haystack' | 'own' | 'label' | 'page' | 'key'>,
    pageLabel: string,
    def: PageDef,
    where: string,
  ) => {
    const pageKey = base.href
    entries.push({
      ...base,
      key: pageKey,
      label: pageLabel,
      page: true,
      own: normalise(`${pageLabel} ${def.keywords}`),
      haystack: normalise(`${pageLabel} ${def.keywords} ${where}`),
    })
    for (const row of def.rows ?? []) {
      if (row.google && !google) continue
      const label = names.row(row.id)
      entries.push({
        ...base,
        key: `${pageKey}#${row.id}`,
        label,
        page: false,
        own: normalise(`${label} ${row.keywords}`),
        haystack: normalise(`${label} ${row.keywords} ${pageLabel} ${where}`),
      })
    }
  }

  for (const section of YOU_SECTIONS) {
    const label = names.you(section)
    add(
      {
        scope: 'you',
        path: `${names.group('you')} › ${label}`,
        href: settingsPaths.you(section),
        section,
        editable: true,
      },
      label,
      YOU_PAGES[section],
      '',
    )
  }
  if (instanceAdmin) {
    for (const section of SERVER_SECTIONS) {
      const label = names.server(section)
      add(
        {
          scope: 'server',
          path: `${names.group('server')} › ${label}`,
          href: settingsPaths.server(section),
          section,
          editable: true,
        },
        label,
        SERVER_PAGES[section],
        '',
      )
    }
  }
  for (const workspace of workspaces) {
    const name = names.workspaceName(workspace)
    for (const section of workspaceSections(workspace)) {
      const label = names.workspace(section)
      add(
        {
          scope: 'workspace',
          path: `${name} › ${label}`,
          href: settingsPaths.workspace(workspace.slug, section),
          workspace,
          section,
          editable: workspaceAccess(workspace, section) === 'edit',
        },
        label,
        WORKSPACE_PAGES[section],
        name,
      )
    }
    if (!showsProjects(workspace)) continue
    for (const project of projects[workspace.id] ?? []) {
      add(
        {
          scope: 'project',
          path: `${name} › ${names.group('projects')} › ${project.name}`,
          href: settingsPaths.project(workspace.slug, project.slug),
          workspace,
          project,
          editable: projectAccess(project) === 'edit',
        },
        names.project(project.name),
        {
          keywords: `${project.name} ${PROJECT_KEYWORDS} ${workspace.kind === 'personal' ? 'sources automations fonti automazioni' : PROJECT_PEOPLE_KEYWORDS}`,
        },
        name,
      )
    }
  }
  return entries
}

/**
 * The entries that match every word typed, best first: a label that starts with the first
 * word, then one that contains it; the current workspace before the others, the person's own
 * settings and the server before a workspace, a workspace before its projects. A setting that
 * matched only through its page's name is left out when the page itself is listed.
 */
export function searchSettings(
  entries: SearchEntry[],
  query: string,
  currentWorkspaceId?: string,
): SearchEntry[] {
  const words = normalise(query).trim().split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const hits = entries.filter((entry) => words.every((word) => entry.haystack.includes(word)))
  const pages = new Set(hits.filter((entry) => entry.page).map((entry) => entry.href))
  const kept = hits.filter(
    (entry) =>
      entry.page || words.every((word) => entry.own.includes(word)) || !pages.has(entry.href),
  )
  const order = new Map<string, number>()
  entries.forEach((entry) => {
    if (entry.workspace && !order.has(entry.workspace.id)) {
      order.set(entry.workspace.id, order.size + 1)
    }
  })
  const first = words[0]!
  const score = (entry: SearchEntry) => {
    const label = normalise(entry.label)
    return (
      (label.startsWith(first) ? 4 : 0) +
      (label.includes(first) ? 2 : 0) +
      (entry.workspace && entry.workspace.id === currentWorkspaceId ? 1.5 : 0) +
      (entry.workspace ? 0 : 1) -
      (entry.project ? 1 : 0)
    )
  }
  return kept
    .map((entry, index) => ({ entry, score: score(entry), index }))
    .sort(
      (a, b) =>
        b.score - a.score ||
        (a.entry.workspace ? order.get(a.entry.workspace.id)! : 0) -
          (b.entry.workspace ? order.get(b.entry.workspace.id)! : 0) ||
        a.index - b.index,
    )
    .map(({ entry }) => entry)
}
