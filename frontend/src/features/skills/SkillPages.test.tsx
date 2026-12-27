import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { davide, project, proposal, renderAt, sara, skill, stubApi, summary } from './fixtures'
import { SkillAgentsPage } from './SkillAgentsPage'
import { SkillLayout } from './SkillLayout'
import { SkillUsagePage } from './SkillUsagePage'
import { SkillVersionsPage } from './SkillVersionsPage'

let role = 'admin'
vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [] }),
  useProjects: () => ({ data: [{ ...project, role }], isPending: false }),
  useInstance: () => ({ data: { capabilities: ['mcp'] } }),
}))

const routes = [
  {
    path: '/w/:workspace/p/:project/skills/:skillId',
    Component: SkillLayout,
    children: [
      { path: 'versions', Component: SkillVersionsPage },
      { path: 'usage', Component: SkillUsagePage },
    ],
  },
  { path: '/w/:workspace/p/:project/skills/:skillId/review', Component: () => <p>review</p> },
]

const v4 = proposal({
  id: 'v4',
  number: 4,
  state: 'approved',
  published: true,
  decided_by: davide,
  decided_at: '2026-11-18T09:00:00Z',
  note: 'Stop on changelog problems',
})
const v3 = proposal({
  id: 'v3',
  number: 3,
  state: 'approved',
  decided_by: davide,
  decided_at: '2026-10-29T09:00:00Z',
  note: 'Note problems at the end',
})

afterEach(async () => {
  cleanup()
  role = 'admin'
  await i18n.changeLanguage('en')
})

describe('a skill out of reach', () => {
  it('answers like something that does not exist', async () => {
    stubApi({
      'GET /api/v1/skills/s1': Response.json(
        { detail: 'Not found', code: 'skill.not_found' },
        { status: 404 },
      ),
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Release notes')).not.toBeInTheDocument()
  })

  it('drops the whole skill, name, actions and title, when a tab read is refused', async () => {
    const titles: unknown[][] = []
    stubApi({
      'GET /api/v1/skills/s1': skill({ description: 'Write release notes for a client.' }),
      'GET /api/v1/skills/s1/usage': Response.json(
        { detail: 'Not found', code: 'skill.not_found' },
        { status: 403 },
      ),
    })
    renderAt('/w/lume/p/ops/skills/s1/usage', routes, undefined, (crumbs) => titles.push(crumbs))
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Release notes/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Write release notes for a client.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'More for this skill' })).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    expect(titles.at(-1)).toEqual(['It does not exist, or you cannot open it'])
  })

  it('shows the skill again once the person leaves a link that was refused', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'GET /api/v1/skills/s1/diff': Response.json(
        { detail: 'Not found', code: 'skill.not_found' },
        { status: 404 },
      ),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1/versions?from=v3&to=gone', routes)
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    expect(await screen.findByRole('list', { name: 'Version history' })).toBeInTheDocument()
    expect(screen.getByRole('navigation')).toBeInTheDocument()
  })

  it('keeps a refused skill hidden on the next tab until it is read again', async () => {
    let reads = 0
    let answer: (value: Response) => void = () => {}
    stubApi({
      'GET /api/v1/skills/s1': () => {
        reads += 1
        if (reads === 1) return skill()
        return new Promise<Response>((resolve) => {
          answer = resolve
        })
      },
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'GET /api/v1/skills/s1/usage': Response.json(
        { detail: 'Not found', code: 'skill.not_found' },
        { status: 403 },
      ),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1/usage', routes)
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    await waitFor(() => expect(reads).toBe(2))
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    expect(
      screen.getByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Release notes/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    await act(async () => answer(Response.json(skill())))
    expect(await screen.findByRole('list', { name: 'Version history' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Release notes/ })).toBeInTheDocument()
  })

  it('never puts the name of a skill from another project in the title', async () => {
    const titles: unknown[][] = []
    stubApi({ 'GET /api/v1/skills/s1': skill({ project_id: 'elsewhere' }) })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes, undefined, (crumbs) => titles.push(crumbs))
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(JSON.stringify(titles)).not.toContain('Release notes')
    expect(titles.at(-1)).toEqual(['It does not exist, or you cannot open it'])
  })
})

describe('the versions of a skill', () => {
  it('suspends the published version at once, without an approval', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'POST /api/v1/skills/s1/suspend': skill({ suspended: true }),
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    const history = await screen.findByRole('list', { name: 'Version history' })
    expect(within(history).getByText('Published')).toBeInTheDocument()
    expect(within(history).getByText('Replaced')).toBeInTheDocument()
    fireEvent.click(within(history).getByRole('button', { name: 'Suspend' }))
    const dialog = await screen.findByRole('dialog', { name: 'Suspend v4?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Suspend' }))
    await waitFor(() => expect(sent('POST', '/api/v1/skills/s1/suspend')).toEqual([null]))
  })

  it('shows the note the reviewer wrote with their decision', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [{ ...v4, decision_note: 'Clear and short, thanks.' }, v3],
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    const history = await screen.findByRole('list', { name: 'Version history' })
    const note = within(history).getByText('Clear and short, thanks.')
    expect(note).toHaveTextContent('Note from Davide Conti')
  })

  it('names nobody on the note of a version withdrawn after a change request', async () => {
    const withdrawn = proposal({
      state: 'withdrawn',
      decided_by: sara,
      decision_note: 'Shorten the steps.',
    })
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [withdrawn, v4],
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    const history = await screen.findByRole('list', { name: 'Version history' })
    const note = within(history).getByText('Shorten the steps.')
    expect(note).toHaveTextContent('Note from the review')
    expect(note).not.toHaveTextContent('Sara Bellini')
  })

  it('brings an old version back only through a new proposal', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'POST /api/v1/skills/s1/rollback': proposal({ id: 'v5', rollback_of_number: 3 }),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Bring back' }))
    const dialog = await screen.findByRole('dialog', { name: 'Bring back v3' })
    expect(within(dialog).getByText(/An admin approves it like any version/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Suspend v4 now' })).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Propose for review' }))
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/s1/review'),
    )
    expect(sent('POST', '/api/v1/skills/s1/rollback')).toEqual([{ version_id: 'v3', note: '' }])
  })

  it('holds a rollback back while another version is in review', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill({ open_proposal: proposal() }),
      'GET /api/v1/skills/s1/versions': [proposal(), v4, v3],
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    const back = await screen.findByRole('button', { name: 'Bring back' })
    expect(back).toBeDisabled()
    expect(back).toHaveAttribute(
      'title',
      'A version is already in review: withdraw it or decide on it first.',
    )
  })

  it('answers not found when the versions are refused after the skill loaded', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': Response.json(
        { detail: 'Not found', code: 'skill.not_found' },
        { status: 404 },
      ),
    })
    renderAt('/w/lume/p/ops/skills/s1/versions', routes)
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
  })

  it('compares two versions file by file', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'GET /api/v1/skills/s1/diff': {
        from_number: 3,
        to_number: 4,
        from_name: 'Release notes',
        to_name: 'Release notes',
        files: [
          {
            path: 'scripts/check.py',
            status: 'modified',
            sha256: 'a'.repeat(64),
            old_sha256: 'b'.repeat(64),
            script: true,
            added: 1,
            removed: 1,
            diff: '@@ -1 +1 @@\n-print(1)\n+print(2)\n',
            hints: [],
          },
          {
            path: 'SKILL.md',
            status: 'unchanged',
            sha256: 'c'.repeat(64),
            old_sha256: 'c'.repeat(64),
            script: false,
            added: 0,
            removed: 0,
            diff: '',
            hints: [],
          },
        ],
      },
    })
    renderAt('/w/lume/p/ops/skills/s1/versions?from=v3&to=v4', routes)
    expect(await screen.findByRole('heading', { name: 'v3 → v4' })).toBeInTheDocument()
    expect(screen.getByText('Changes a script')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'scripts/check.py' })).toHaveTextContent('print(2)')
  })

  it('counts a deleted script among the changed files, not the scripts that change', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'GET /api/v1/skills/s1/diff': {
        from_number: 3,
        to_number: 4,
        from_name: 'Release notes',
        to_name: 'Release notes',
        files: [
          {
            path: 'scripts/check.py',
            status: 'removed',
            sha256: null,
            old_sha256: 'b'.repeat(64),
            script: true,
            added: 0,
            removed: 1,
            diff: '@@ -1 +0,0 @@\n-print(1)\n',
            hints: [],
          },
        ],
      },
    })
    renderAt('/w/lume/p/ops/skills/s1/versions?from=v3&to=v4', routes)
    expect(await screen.findByRole('heading', { name: 'v3 → v4' })).toBeInTheDocument()
    expect(screen.getByText(/1 file changed/)).toBeInTheDocument()
    expect(screen.queryByText(/Changes a script/)).not.toBeInTheDocument()
  })
})

describe('the usage of a skill', () => {
  it('tells who is behind and states what it cannot see', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/usage': {
        published_number: 4,
        entries: [
          {
            user: sara,
            client: 'claude_code',
            installation_id: 'mac-1',
            version_number: 4,
            reported_at: '2026-12-01T09:00:00Z',
            behind: false,
          },
          {
            user: davide,
            client: 'claude_code',
            installation_id: 'mac-2',
            version_number: 3,
            reported_at: '2026-11-20T09:00:00Z',
            behind: true,
          },
          {
            user: davide,
            client: 'claude_ai',
            installation_id: '',
            version_number: 4,
            reported_at: '2026-11-21T09:00:00Z',
            behind: false,
          },
        ],
      },
    })
    renderAt('/w/lume/p/ops/skills/s1/usage', routes)
    expect(
      await screen.findByText('2 people on 2 computers: 1 on v4, 1 behind.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Behind')).toBeInTheDocument()
    expect(
      screen.getByText(
        '1 person downloaded a zip from Syna; the row shows their latest download. We do not know whether it is in use.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'What this page cannot see' })).toBeInTheDocument()
  })
  it('tells a member only about their own latest zip download', async () => {
    role = 'editor'
    stubApi({
      'GET /api/v1/skills/s1': skill({ role: 'editor' }),
      'GET /api/v1/skills/s1/usage': { published_number: 4, entries: [] },
    })
    renderAt('/w/lume/p/ops/skills/s1/usage', routes)
    expect(
      await screen.findByText('You have not downloaded a zip of this skill.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Nobody has downloaded a zip of this skill.')).not.toBeInTheDocument()
  })
})

describe('the agents page', () => {
  it('leads with the skills extension and names each fallback apart', async () => {
    stubApi({})
    renderAt('/w/lume/p/ops/skills/agents', [
      { path: '/w/:workspace/p/:project/skills/agents', Component: SkillAgentsPage },
    ])
    expect(
      await screen.findByRole('heading', {
        name: 'Clients with the skills extension load them from Syna',
      }),
    ).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual([
      '',
      'Claude Code and the skills extension',
      'ChatGPT and other MCP clients',
      'Sync client',
      'Claude.ai',
    ])
    const scripts = within(table).getByRole('row', { name: /^Scripts/ })
    expect(
      within(scripts)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['Yes, as approved files', 'No', 'Yes, pinned on disk', 'Yes, as files'])
    fireEvent.click(screen.getByRole('button', { name: /Sync client/ }))
    expect(screen.getByText(/such as claude -p, the Agent SDK or CI/)).toBeInTheDocument()
  })

  it('downloads the published version as a zip and records only the download', async () => {
    const created: Blob[] = []
    URL.createObjectURL = (blob: Blob) => {
      created.push(blob)
      return 'blob:zip'
    }
    URL.revokeObjectURL = () => {}
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const { sent } = stubApi({
      'GET /api/v1/projects/p1/skills': [
        summary(),
        summary({ id: 's2', name: 'Draft only', published_number: null }),
      ],
      'GET /api/v1/skills/s1/versions': [v4, v3],
      'GET /api/v1/skill-versions/v4': {
        ...v4,
        slug: 'release-notes',
        skill_md: '---\nname: "release-notes"\n---\n',
        files: [{ path: 'scripts/check.py', content: 'print(1)\n', script: true }],
      },
      'POST /api/v1/skills/s1/usage': null,
    })
    renderAt('/w/lume/p/ops/skills/agents?client=zip', [
      { path: '/w/:workspace/p/:project/skills/agents', Component: SkillAgentsPage },
    ])
    const list = await screen.findByRole('list', { name: 'Published skills' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    fireEvent.click(within(list).getByRole('button', { name: 'Download zip' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skills/s1/usage')).toEqual([
        { client: 'claude_ai', content_hash: 'a'.repeat(64) },
      ]),
    )
    expect(click).toHaveBeenCalled()
    const text = new TextDecoder().decode(await created[0]!.arrayBuffer())
    expect(text).toContain('release-notes/SKILL.md')
    expect(text).toContain('release-notes/scripts/check.py')
    click.mockRestore()
  })

  it('packages no skill whose agent name is a device name, and says how to get one', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const { sent } = stubApi({
      'GET /api/v1/projects/p1/skills': [summary({ slug: 'con' })],
      'GET /api/v1/skills/s1/versions': [v4],
      'GET /api/v1/skill-versions/v4': {
        ...v4,
        slug: 'con',
        skill_md: '---\nname: "con"\n---\n',
        files: [],
      },
      'POST /api/v1/skills/s1/usage': null,
    })
    renderAt('/w/lume/p/ops/skills/agents?client=zip', [
      { path: '/w/:workspace/p/:project/skills/agents', Component: SkillAgentsPage },
    ])
    const list = await screen.findByRole('list', { name: 'Published skills' })
    fireEvent.click(within(list).getByRole('button', { name: 'Download zip' }))
    expect(
      await screen.findByText(
        /Duplicate the skill under another agent name, have the copy approved/,
      ),
    ).toBeInTheDocument()
    expect(click).not.toHaveBeenCalled()
    expect(sent('POST', '/api/v1/skills/s1/usage')).toEqual([])
    click.mockRestore()
  })

  it('downloads nothing when the version was suspended in between', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const { sent } = stubApi({
      'GET /api/v1/projects/p1/skills': [summary()],
      'GET /api/v1/skills/s1/versions': [v4],
      'GET /api/v1/skill-versions/v4': {
        ...v4,
        published: false,
        suspended_at: '2026-11-27T09:00:00Z',
        slug: 'release-notes',
        skill_md: '',
        files: [],
      },
    })
    renderAt('/w/lume/p/ops/skills/agents?client=zip', [
      { path: '/w/:workspace/p/:project/skills/agents', Component: SkillAgentsPage },
    ])
    const list = await screen.findByRole('list', { name: 'Published skills' })
    fireEvent.click(within(list).getByRole('button', { name: 'Download zip' }))
    expect(
      await screen.findByText('This skill has no published version any more.'),
    ).toBeInTheDocument()
    expect(click).not.toHaveBeenCalled()
    expect(sent('POST', '/api/v1/skills/s1/usage')).toEqual([])
    click.mockRestore()
  })
})
