import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { ProjectRefusal } from '@/features/projects/scope'
import { project, proposal, renderAt, review, stubApi, summary } from './fixtures'
import { SkillsPage } from './SkillsPage'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [{ rank: 10, name: 'Internal', color: null }] }),
  useProjects: () => ({ data: [project], isPending: false }),
}))

const listPath = `/api/v1/projects/${project.id}/skills`

function show() {
  return renderAt('/w/lume/p/ops/skills', [
    { path: '/w/:workspace/p/:project/skills', Component: SkillsPage },
    { path: '/w/:workspace/p/:project/skills/:skillId', Component: () => null },
  ])
}

afterEach(async () => {
  cleanup()
  await i18n.changeLanguage('en')
})

describe('the skills of a project', () => {
  it('separates what clients receive from what is on its way', async () => {
    stubApi({
      [`GET ${listPath}`]: [
        summary({ open_proposal: proposal() }),
        summary({
          id: 's2',
          name: 'Client brief',
          published_number: null,
          published_at: null,
          has_unproposed_changes: true,
        }),
        summary({
          id: 's3',
          name: 'Figma handoff',
          open_proposal: proposal({ id: 'v3', number: 3, state: 'changes_requested' }),
        }),
      ],
    })
    show()
    const list = await screen.findByRole('list', { name: 'Skills' })
    const rows = within(list).getAllByRole('listitem')
    expect(rows).toHaveLength(3)
    expect(within(rows[0]!).getByText('v4')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('v5 in review')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('Davide Conti approves')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('Never published')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('Draft')).toBeInTheDocument()
    expect(within(rows[2]!).getByText('Changes requested')).toBeInTheDocument()
    expect(within(rows[0]!).getByRole('link', { name: /Release notes/ })).toHaveAttribute(
      'href',
      '/w/lume/p/ops/skills/s1',
    )

    fireEvent.click(screen.getByRole('radio', { name: /In review/ }))
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
  })

  it('explains the cycle when there is no skill yet, in Italian too', async () => {
    await i18n.changeLanguage('it')
    stubApi({ [`GET ${listPath}`]: [] })
    show()
    expect(
      await screen.findByRole('heading', { name: 'Ancora nessuna skill in questo progetto' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Falla approvare.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Scrivi la prima skill' })).toBeInTheDocument()
  })

  it('says when a search finds nothing and offers the way back', async () => {
    stubApi({
      [`GET ${listPath}`]: [summary()],
      [`GET ${listPath}?q=zebra`]: [],
    })
    show()
    await screen.findByRole('list', { name: 'Skills' })
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search skills' }), {
      target: { value: 'zebra' },
    })
    expect(await screen.findByText('No skill matches “zebra”')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show all skills' }))
    expect(await screen.findByRole('list', { name: 'Skills' })).toBeInTheDocument()
  })

  it('shows a loading state, then the rows', async () => {
    let answer!: (value: Response) => void
    stubApi({ [`GET ${listPath}`]: () => new Promise<Response>((done) => (answer = done)) })
    show()
    expect(await screen.findByText('Loading skills')).toBeInTheDocument()
    await act(async () => answer(Response.json([summary()])))
    await waitFor(() => expect(screen.queryByText('Loading skills')).not.toBeInTheDocument())
  })

  it('answers not found as a whole when the list is refused, cached rows and counts included', async () => {
    let refused = false
    stubApi({
      [`GET ${listPath}`]: () =>
        refused
          ? Response.json({ detail: 'Not found', code: 'project.not_found' }, { status: 404 })
          : [summary({ open_proposal: proposal() })],
    })
    const { client } = show()
    await screen.findByRole('list', { name: 'Skills' })
    refused = true
    await act(() => client.refetchQueries())
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /In review/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Use them in your agents/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Release notes')).not.toBeInTheDocument()
  })

  it('lets the project layout drop its header when the list is refused', async () => {
    const refuse = vi.fn()
    stubApi({
      [`GET ${listPath}`]: Response.json(
        { detail: 'Not found', code: 'project.not_found' },
        { status: 403 },
      ),
    })
    renderAt(
      '/w/lume/p/ops/skills',
      [{ path: '/w/:workspace/p/:project/skills', Component: SkillsPage }],
      (tree) => <ProjectRefusal.Provider value={refuse}>{tree}</ProjectRefusal.Provider>,
    )
    await waitFor(() => expect(refuse).toHaveBeenCalled())
    expect(screen.queryByText("This couldn't be loaded")).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Skills' })).not.toBeInTheDocument()
  })

  it('creates a draft and opens it', async () => {
    const { sent } = stubApi({
      [`GET ${listPath}`]: [],
      [`POST ${listPath}`]: { ...summary({ id: 'new' }) },
    })
    const { router } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Write the first skill' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create draft' }))
    expect(within(dialog).getByText('Give the skill a name.')).toBeInTheDocument()
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Release notes' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create draft' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/new'))
    expect(sent('POST', listPath)).toEqual([{ name: 'Release notes' }])
  })
})

describe('approving skills together', () => {
  it('approves the ones left ticked, without marking any file as read', async () => {
    const waiting = (id: string, name: string, version: string) =>
      summary({ id, name, open_proposal: proposal({ id: version, content_hash: version }) })
    const read = (version: string) =>
      review({
        version: { ...review().version, id: version, content_hash: version },
        can_approve: true,
        blockers: [],
      })
    const api = stubApi({
      [`GET ${listPath}`]: [waiting('s1', 'Links', 'v1'), waiting('s2', 'Invoices', 'v2')],
      'GET /api/v1/skill-versions/v1/review': read('v1'),
      'GET /api/v1/skill-versions/v2/review': read('v2'),
      'POST /api/v1/skill-versions/v1/approve': read('v1').version,
      'POST /api/v1/skill-versions/v2/approve': read('v2').version,
    })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Approve together (2)' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Approve skills together' }))
    fireEvent.click(dialog.getByRole('checkbox', { name: 'Invoices' }))
    fireEvent.click(await dialog.findByRole('button', { name: 'Approve 1 skill' }))
    await waitFor(() =>
      expect(api.sent('POST', '/api/v1/skill-versions/v1/approve')).toEqual([
        { content_hash: 'v1', note: '' },
      ]),
    )
    expect(api.sent('POST', '/api/v1/skill-versions/v2/approve')).toEqual([])
  })

  it('leaves out a proposal whose content changed since the list was read', async () => {
    const api = stubApi({
      [`GET ${listPath}`]: [
        summary({ open_proposal: proposal({ id: 'v1', content_hash: 'before' }) }),
      ],
      'GET /api/v1/skill-versions/v1/review': review({
        name: 'The proposed name',
        version: { ...review().version, id: 'v1', content_hash: 'after' },
      }),
    })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Approve 1' }))
    const dialog = within(await screen.findByRole('dialog', { name: 'Approve skills together' }))
    expect(await dialog.findByText(/It changed while this was open/)).toBeVisible()
    expect(dialog.getByRole('checkbox', { name: 'The proposed name' })).toBeDisabled()
    expect(dialog.getByRole('button', { name: /^Approve \d/ })).toBeDisabled()
    expect(api.sent('POST', '/api/v1/skill-versions/v1/approve')).toEqual([])
  })
})
