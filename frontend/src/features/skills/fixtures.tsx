import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactNode } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import type { RouteObject } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ProjectScopeContext } from '@/features/projects/scope'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'
import { Toaster } from '@/lib/toast'
import type { Skill, SkillReview, SkillSummary, SkillVersionSummary } from './api'

export const workspace = {
  id: 'w1',
  slug: 'lume',
  name: 'Studio Lume',
  kind: 'company',
  role: 'member',
  clearance_rank: 30,
} as unknown as Workspace

export const project = {
  id: 'p1',
  workspace_id: 'w1',
  slug: 'ops',
  name: 'Operations',
  default_level_rank: 10,
  role: 'admin',
} as unknown as Project

export const sara = { user_id: 'sara', name: 'Sara Bellini' }
export const davide = { user_id: 'davide', name: 'Davide Conti' }

export function proposal(overrides: Partial<SkillVersionSummary> = {}): SkillVersionSummary {
  return {
    id: 'v5',
    number: 5,
    revision: 1,
    state: 'in_review',
    content_hash: 'a'.repeat(64),
    note: 'Check the links before sending.',
    rollback_of_number: null,
    base_number: 4,
    proposed_by: sara,
    proposed_at: '2026-11-26T10:58:00Z',
    reviewer: davide,
    decided_by: null,
    decided_at: null,
    decision_note: '',
    approved_hash: null,
    suspended_at: null,
    suspended_by: null,
    published: false,
    ...overrides,
  }
}

export function summary(overrides: Partial<SkillSummary> = {}): SkillSummary {
  return {
    id: 's1',
    workspace_id: 'w1',
    project_id: 'p1',
    level_rank: 10,
    slug: 'release-notes',
    name: 'Release notes',
    description: 'Use it when you write the release notes of a site for a client.',
    published_number: 4,
    published_at: '2026-11-18T09:00:00Z',
    suspended: false,
    open_proposal: null,
    has_unproposed_changes: false,
    updated_at: '2026-11-26T10:58:00Z',
    trashed_at: null,
    role: 'admin',
    ...overrides,
  }
}

export function skill(overrides: Partial<Skill> = {}): Skill {
  return {
    ...summary(),
    draft_revision: 3,
    draft_hash: 'b'.repeat(64),
    body: '# Release notes\n\nRun `python3 scripts/check.py` first.\n',
    skill_md: '',
    files: [
      {
        path: 'scripts/check.py',
        content: 'print(1)\n',
        sha256: 'c'.repeat(64),
        size: 9,
        binary: false,
        mime_type: 'text/plain',
        script: true,
      },
    ],
    issues: [],
    file_changes: [
      {
        path: 'SKILL.md',
        status: 'unchanged',
        sha256: 'd'.repeat(64),
        old_sha256: 'd'.repeat(64),
        binary: false,
        mime_type: 'text/plain',
        size: null,
        old_size: null,
        image: null,
        old_image: null,
        script: false,
        added: 0,
        removed: 0,
        diff: '',
        hints: [],
      },
      {
        path: 'scripts/check.py',
        status: 'unchanged',
        sha256: 'c'.repeat(64),
        old_sha256: 'c'.repeat(64),
        binary: false,
        mime_type: 'text/plain',
        size: null,
        old_size: null,
        image: null,
        old_image: null,
        script: true,
        added: 0,
        removed: 0,
        diff: '',
        hints: [],
      },
    ],
    created_by_id: 'sara',
    created_at: '2026-10-02T09:00:00Z',
    duplicated_from_id: null,
    ...overrides,
  }
}

export function review(overrides: Partial<SkillReview> = {}): SkillReview {
  return {
    version: proposal(),
    skill_id: 's1',
    name: 'Release notes',
    base_name: 'Release notes',
    files: [
      {
        path: 'scripts/check_links.py',
        status: 'added',
        sha256: 'e'.repeat(64),
        old_sha256: null,
        binary: false,
        mime_type: 'text/plain',
        size: null,
        old_size: null,
        image: null,
        old_image: null,
        script: true,
        added: 2,
        removed: 0,
        diff: '--- a/scripts/check_links.py\n+++ b/scripts/check_links.py\n@@ -0,0 +1,2 @@\n+import urllib.request\n+urllib.request.urlopen(url)\n',
        hints: [{ kind: 'network', line: 2, match: 'urllib.request.urlopen' }],
        seen: false,
      },
      {
        path: 'SKILL.md',
        status: 'modified',
        sha256: 'f'.repeat(64),
        old_sha256: 'd'.repeat(64),
        binary: false,
        mime_type: 'text/plain',
        size: null,
        old_size: null,
        image: null,
        old_image: null,
        script: false,
        added: 1,
        removed: 1,
        diff: '@@ -1,2 +1,2 @@\n # Release notes\n-Old line\n+New line\n',
        hints: [],
        seen: true,
      },
    ],
    unchanged: ['references/tone.md'],
    comments: [],
    can_approve: false,
    blockers: ['unseen_files'],
    unseen: ['scripts/check_links.py'],
    is_author: false,
    eligible_reviewers: [davide],
    ...overrides,
  }
}

/** Answers the API calls of a test: `routes` maps "METHOD path" to a body or a function. */
export function stubApi(routes: Record<string, unknown | ((request: Request) => unknown)>): {
  calls: Request[]
  sent: (method: string, path: string) => unknown[]
} {
  const calls: Request[] = []
  const bodies: { key: string; body: unknown }[] = []
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init)
    calls.push(request)
    const url = new URL(request.url, 'http://localhost')
    const text = request.method === 'GET' ? '' : await request.clone().text()
    const key = `${request.method} ${url.pathname}`
    // A multipart body (a file) is kept as its raw text, for the test that sends it to read.
    const multipart = request.headers.get('content-type')?.startsWith('multipart/form-data')
    bodies.push({ key, body: multipart ? text : text ? JSON.parse(text) : null })
    const answer = routes[`${key}${url.search}`] ?? routes[key]
    if (answer === undefined) return Response.json({ detail: 'not stubbed' }, { status: 404 })
    const value: unknown = typeof answer === 'function' ? await answer(request) : answer
    if (value instanceof Response) return value
    return value === null ? new Response(null, { status: 204 }) : Response.json(value)
  }) as typeof fetch
  const sent = (method: string, path: string) =>
    bodies.filter((item) => item.key === `${method} ${path}`).map((item) => item.body)
  return { calls, sent }
}

/** Renders `routes` at `path` inside the shell, the project scope and a fresh query client. */
export function renderAt(
  path: string,
  routes: RouteObject[],
  wrap?: (node: ReactNode) => ReactNode,
  setTitle: (crumbs: unknown[]) => void = () => {},
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const tree = (
    <QueryClientProvider client={client}>
      <ShellPageContext.Provider
        value={{
          workspace,
          setTitle,
          topBarSlots: { level: null, presence: null, actions: null },
        }}
      >
        <ProjectScopeContext.Provider value={project}>
          <TooltipProvider>
            <Toaster>
              <RouterProvider router={router} />
            </Toaster>
          </TooltipProvider>
        </ProjectScopeContext.Provider>
      </ShellPageContext.Provider>
    </QueryClientProvider>
  )
  return { ...render(wrap ? wrap(tree) : tree), router, client }
}
