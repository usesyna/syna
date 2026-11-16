import type { Person } from '@/components/ui/Avatar'
import type { Level, Status } from '@/components/ui/Badge'
import type { CitationMemory } from '@/components/ui/Citation'
import type {
  SidebarProject,
  SidebarSource,
  SidebarUser,
  SidebarWorkspace,
} from '@/features/shell/Sidebar'

// Static data reproducing design/reference/app.html. Page and chat text is
// user content, so it stays in the language it was written in.

export const SHELL_PATH = '/dev/shell'
const at = (anchor: string) => `${SHELL_PATH}#${anchor}`

export const people = {
  marta: { name: 'Marta Rossi', initials: 'MR', identity: 1 },
  luca: { name: 'Luca Bianchi', initials: 'LB', identity: 2 },
  sara: { name: 'Sara Conti', initials: 'SC', identity: 3 },
  gabriele: { name: 'Gabriele', initials: 'G', identity: 5 },
} satisfies Record<string, Person>

export const workspace: SidebarWorkspace = { id: 'acme', name: 'Acme Corp', identity: 6 }
export const workspaces: SidebarWorkspace[] = [
  workspace,
  { id: 'personal', name: 'Personal', identity: 5 },
]

export const navTargets = {
  home: at('home'),
  ask: at('ask'),
  memories: at('memories'),
  review: at('review'),
}
export const reviewCount = 12

export const projects: SidebarProject[] = [
  {
    id: 'atlas',
    name: 'Atlas Platform',
    identity: 1,
    defaultExpanded: true,
    items: [
      {
        id: 'auth',
        title: 'Authentication redesign',
        kind: 'page',
        href: SHELL_PATH,
        current: true,
      },
      { id: 'onboarding', title: 'Onboarding guide', kind: 'page', href: at('onboarding') },
      { id: 'roadmap', title: 'Roadmap', kind: 'database', href: at('roadmap') },
      {
        id: 'architecture',
        title: 'System architecture',
        kind: 'whiteboard',
        href: at('architecture'),
      },
    ],
  },
  {
    id: 'mobile',
    name: 'Mobile App',
    identity: 4,
    items: [
      { id: 'release', title: 'Release checklist', kind: 'page', href: at('release') },
      { id: 'bugs', title: 'Bug triage', kind: 'database', href: at('bugs') },
    ],
  },
]

export const sources: SidebarSource[] = [
  {
    id: 'github',
    name: 'GitHub',
    kind: 'github',
    href: at('github'),
    sync: { state: 'synced', minutesAgo: 2 },
  },
  {
    id: 'jira',
    name: 'Jira',
    kind: 'jira',
    href: at('jira'),
    sync: { state: 'synced', minutesAgo: 5 },
  },
  {
    id: 'webhooks',
    name: 'Webhooks',
    kind: 'webhook',
    href: at('webhooks'),
    sync: { state: 'live' },
  },
]

export const user: Omit<SidebarUser, 'role'> = { name: 'Gabriele', identity: 5 }

export const page = {
  title: 'Authentication redesign',
  level: 'internal' as Level,
  editedBy: people.marta.name,
  editedMinutesAgo: 4,
  createdBy: people.gabriele.name,
  createdOn: '2026-10-02',
  editors: [people.marta, people.luca],
}

export const jiraIssue: CitationMemory = {
  source: 'jira',
  citeKey: 'ATL-482',
  title: 'SSO login fails for Okta users',
  origin: 'Atlas',
  kind: 'Bug',
  excerpt:
    'Okta users land in a redirect loop after signing in through the enterprise pilot tenant.',
  footnote: 'Opened Oct 14, 2026',
  level: 'internal',
  url: 'https://jira.example.com/browse/ATL-482',
}

export const pullRequest: CitationMemory = {
  source: 'github',
  citeKey: 'PR #213',
  title: 'Add OIDC provider',
  origin: 'acme/atlas',
  kind: 'Pull request #213',
  excerpt:
    'Adds a generic OIDC provider behind the new auth service, with discovery, PKCE and state validation. Okta is the first tenant configured; Azure AD follows once account linking lands.',
  footnote: 'Merged Oct 21, 2026',
  level: 'internal',
  autoExtracted: true,
  url: 'https://github.com/acme/atlas/pull/213',
}

export const openQuestions = [
  { id: 'q1', text: 'Confirm the Okta tenant configuration with IT', who: 'Marta', done: true },
  { id: 'q2', text: 'How long should sessions last for OIDC users?', who: 'Luca', done: false },
  { id: 'q3', text: 'Do SSO-only accounts keep password reset?', who: 'Gabriele', done: false },
]

export interface RoadmapRow {
  id: string
  name: string
  status: Status
  owner: Person
  due: string
  soon?: boolean
}

export const roadmap: RoadmapRow[] = [
  {
    id: 'r1',
    name: 'Session service migration',
    status: 'done',
    owner: people.gabriele,
    due: '2026-11-04',
  },
  {
    id: 'r2',
    name: 'Okta SSO via OIDC',
    status: 'progress',
    owner: people.marta,
    due: '2026-11-28',
    soon: true,
  },
  {
    id: 'r3',
    name: 'Local login with passkeys',
    status: 'planned',
    owner: people.luca,
    due: '2026-12-12',
  },
  { id: 'r4', name: 'Admin audit log', status: 'planned', owner: people.sara, due: '2027-01-15' },
]

export const conversation = {
  scope: { name: 'Atlas Platform', identity: 1 as const },
  question: 'Why did we move the SSO deadline?',
  memoriesRead: 14,
  sourcesRead: 2,
  sources: [
    { ...jiraIssue, date: '2026-10-14' },
    { ...pullRequest, date: '2026-10-21' },
  ],
}

/** Formats an ISO date for the current language, for example "Nov 4, 2026". */
export function formatDate(iso: string, language: string, withYear = true): string {
  return new Intl.DateTimeFormat(language, {
    month: 'short',
    day: 'numeric',
    year: withYear ? 'numeric' : undefined,
    timeZone: 'UTC',
  }).format(new Date(`${iso}T00:00:00Z`))
}
