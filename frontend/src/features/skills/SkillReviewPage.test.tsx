import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { davide, project, proposal, renderAt, review, sara, skill, stubApi } from './fixtures'
import { SkillLayout } from './SkillLayout'
import { SkillReviewPage } from './SkillReviewPage'

let me = davide.user_id
vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [] }),
  useProjects: () => ({ data: [project], isPending: false }),
  useMe: () => ({ data: { user: { id: me } } }),
}))

const routes = [
  {
    path: '/w/:workspace/p/:project/skills/:skillId',
    Component: SkillLayout,
    children: [{ path: 'review', Component: SkillReviewPage }],
  },
  { path: '/w/:workspace/p/:project/skills/:skillId/versions', Component: () => null },
]

function show(data = review()) {
  const api = stubApi({
    'GET /api/v1/skills/s1': skill({ open_proposal: proposal() }),
    'GET /api/v1/skill-versions/v5/review': data,
    'PUT /api/v1/skill-versions/v5/seen': review({
      files: data.files.map((file) => ({ ...file, seen: true })),
      can_approve: true,
      blockers: [],
      unseen: [],
    }),
    'POST /api/v1/skill-versions/v5/approve': { ...proposal({ state: 'approved' }) },
    'POST /api/v1/skill-versions/v5/request-changes': {
      ...proposal({ state: 'changes_requested' }),
    },
    'POST /api/v1/skill-versions/v5/comments': {
      id: 'c1',
      version_id: 'v5',
      revision: 1,
      path: 'scripts/check_links.py',
      line: 2,
      body: 'Add a timeout',
      author: davide,
      created_at: '2026-11-27T09:00:00Z',
    },
  })
  return { ...renderAt('/w/lume/p/ops/skills/s1/review', routes), ...api }
}

afterEach(async () => {
  cleanup()
  me = davide.user_id
  await i18n.changeLanguage('en')
})

describe('the review of a skill version', () => {
  it('puts scripts first in coral, with what they seem to touch', async () => {
    show()
    expect(await screen.findByRole('heading', { name: 'v5 to approve' })).toBeInTheDocument()
    const callout = screen.getByRole('region', { name: 'Scripts in this version' })
    expect(within(callout).getByText('This version changes a script')).toBeInTheDocument()
    expect(within(callout).getByText(/scripts\/check_links\.py/)).toBeInTheDocument()
    const file = screen.getByRole('region', { name: 'scripts/check_links.py' })
    expect(within(file).getByText('opens network connections')).toBeInTheDocument()
    expect(within(file).getByText('runs on the team’s computers')).toBeInTheDocument()
  })

  it('keeps a deleted script in the diff and the checklist, without saying it will run', async () => {
    show(
      review({
        files: [
          {
            path: 'scripts/old.py',
            status: 'removed',
            sha256: null,
            old_sha256: 'e'.repeat(64),
            binary: false,
            mime_type: 'text/plain',
            size: null,
            old_size: null,
            script: true,
            added: 0,
            removed: 1,
            diff: '@@ -1 +0,0 @@\n-import os\n',
            hints: [],
            seen: false,
          },
        ],
        unseen: ['scripts/old.py'],
      }),
    )
    const file = await screen.findByRole('region', { name: 'scripts/old.py' })
    expect(within(file).getByText('import os')).toBeInTheDocument()
    expect(within(file).getByRole('checkbox', { name: 'Read' })).toBeInTheDocument()
    expect(within(file).queryByText('runs on the team’s computers')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('region', { name: 'Scripts in this version' }),
    ).not.toBeInTheDocument()
  })

  it('places line comments on the old lines of a removed file', async () => {
    const removed = review({
      files: [
        {
          path: 'references/old.md',
          status: 'removed',
          sha256: null,
          old_sha256: 'e'.repeat(64),
          binary: false,
          mime_type: 'text/plain',
          size: null,
          old_size: null,
          script: false,
          added: 0,
          removed: 2,
          diff: '@@ -1,2 +0,0 @@\n-First line\n-Second line\n',
          hints: [],
          seen: false,
        },
      ],
      unseen: ['references/old.md'],
      comments: [
        {
          id: 'c0',
          version_id: 'v5',
          revision: 1,
          path: 'references/old.md',
          line: 1,
          body: 'Keep this one',
          author: sara,
          created_at: '2026-11-27T08:00:00Z',
        },
      ],
    })
    const { sent } = show(removed)
    const file = await screen.findByRole('region', { name: 'references/old.md' })
    expect(within(file).getByText('Keep this one')).toBeInTheDocument()
    fireEvent.click(within(file).getByRole('button', { name: 'Comment on line 2' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Comment on line 2' }), {
      target: { value: 'Why remove it?' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Comment' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skill-versions/v5/comments')).toEqual([
        { revision: 1, path: 'references/old.md', line: 2, body: 'Why remove it?' },
      ]),
    )
  })

  it('keeps approval until every changed file is read, then approves the exact content', async () => {
    const { sent } = show()
    const approve = await screen.findByRole('button', { name: 'Approve and publish v5' })
    expect(approve).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(approve)
    expect(
      screen.getByText(
        'Mark every changed file as read first: one is still to read, in the list of files.',
      ),
    ).toHaveClass('text-danger-text')
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])

    fireEvent.click(screen.getByRole('checkbox', { name: 'Read' }))
    await waitFor(() => expect(approve).not.toHaveAttribute('aria-disabled'))
    expect(sent('PUT', '/api/v1/skill-versions/v5/seen')).toEqual([
      { path: 'scripts/check_links.py', sha256: 'e'.repeat(64), old_sha256: null, seen: true },
    ])
    fireEvent.click(approve)
    const dialog = await screen.findByRole('dialog', { name: 'Approve and publish v5?' })
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    fireEvent.change(within(dialog).getByLabelText(/Note for the authors/), {
      target: { value: 'Thanks, the timeout helps.' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve and publish v5' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([
        { content_hash: 'a'.repeat(64), note: 'Thanks, the timeout helps.' },
      ]),
    )
  })

  it('asks what to change before sending a change request without a note', async () => {
    const { sent } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Ask for changes' }))
    const dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ask for changes' }))
    expect(
      within(dialog).getByText('Write what needs to change: the authors read it first.'),
    ).toBeInTheDocument()
    fireEvent.change(within(dialog).getByLabelText('What needs to change'), {
      target: { value: '   ' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ask for changes' }))
    expect(sent('POST', '/api/v1/skill-versions/v5/request-changes')).toEqual([])

    fireEvent.change(within(dialog).getByLabelText('What needs to change'), {
      target: { value: 'Limit the requests.' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ask for changes' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skill-versions/v5/request-changes')).toEqual([
        { content_hash: 'a'.repeat(64), note: 'Limit the requests.' },
      ]),
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('drops a change request note whose dialog was cancelled', async () => {
    const { sent } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Ask for changes' }))
    let dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    fireEvent.change(within(dialog).getByLabelText('What needs to change'), {
      target: { value: 'Not this after all.' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: 'Ask for changes' }))
    dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    expect(within(dialog).getByLabelText('What needs to change')).toHaveValue('')
    expect(sent('POST', '/api/v1/skill-versions/v5/request-changes')).toEqual([])
  })

  it('keeps the decision in the bar at the bottom, with its keys', async () => {
    show()
    const bar = await screen.findByRole('region', { name: 'Your decision' })
    expect(bar).toHaveClass('sticky', 'bottom-0')
    expect(within(bar).getByText('Read 1 of 2')).toBeInTheDocument()
    expect(within(bar).getByRole('button', { name: 'Approve and publish v5' })).toHaveAttribute(
      'aria-keyshortcuts',
      'A',
    )
    expect(within(bar).getByRole('button', { name: 'Ask for changes' })).toHaveAttribute(
      'aria-keyshortcuts',
      'R',
    )
    expect(screen.queryByRole('textbox', { name: /Note for the authors/ })).not.toBeInTheDocument()
  })

  it('opens the approval with A only once every changed file is read', async () => {
    const { sent } = show()
    const approve = await screen.findByRole('button', { name: 'Approve and publish v5' })
    fireEvent.keyDown(document.body, { key: 'a' })
    expect(
      screen.getByText(
        'Mark every changed file as read first: one is still to read, in the list of files.',
      ),
    ).toHaveClass('text-danger-text')
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])

    fireEvent.keyDown(document.body, { key: 'v' })
    await waitFor(() => expect(approve).not.toHaveAttribute('aria-disabled'))
    fireEvent.keyDown(document.body, { key: 'a' })
    // A key alone never publishes: it opens the approval, in its note.
    const dialog = await screen.findByRole('dialog', { name: 'Approve and publish v5?' })
    await waitFor(() => expect(within(dialog).getByLabelText(/Note for the authors/)).toHaveFocus())
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve and publish v5' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([
        { content_hash: 'a'.repeat(64), note: '' },
      ]),
    )
  })

  it('asks for changes with R, starting in the note', async () => {
    const { sent } = show()
    await screen.findByRole('region', { name: 'Your decision' })
    fireEvent.keyDown(document.body, { key: 'r' })
    const dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    await waitFor(() => expect(within(dialog).getByLabelText('What needs to change')).toHaveFocus())
    // Typed in the note, the keys are text: nothing is approved or sent.
    fireEvent.keyDown(within(dialog).getByLabelText('What needs to change'), { key: 'a' })
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    expect(sent('POST', '/api/v1/skill-versions/v5/request-changes')).toEqual([])
  })

  it('gives the focus back to the button of the decision when its dialog closes', async () => {
    show(
      review({
        files: review().files.map((file) => ({ ...file, seen: true })),
        can_approve: true,
        blockers: [],
        unseen: [],
      }),
    )
    const changes = await screen.findByRole('button', { name: 'Ask for changes' })
    fireEvent.keyDown(document.body, { key: 'r' })
    let dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    fireEvent.keyDown(within(dialog).getByLabelText('What needs to change'), { key: 'Escape' })
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    await waitFor(() => expect(changes).toHaveFocus())

    fireEvent.keyDown(document.body, { key: 'a' })
    dialog = await screen.findByRole('dialog', { name: 'Approve and publish v5?' })
    fireEvent.keyDown(within(dialog).getByLabelText(/Note for the authors/), { key: 'Escape' })
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Approve and publish v5' })).toHaveFocus(),
    )
  })

  it('says nothing stays in the history when no version is published yet', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill({
        open_proposal: proposal({ number: 1, base_number: null }),
        published_number: null,
        published_at: null,
      }),
      'GET /api/v1/skill-versions/v5/review': review({
        version: proposal({ number: 1, base_number: null }),
        files: review().files.map((file) => ({ ...file, seen: true })),
        can_approve: true,
        blockers: [],
        unseen: [],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1/review', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve and publish v1' }))
    let dialog = await screen.findByRole('dialog', { name: 'Approve and publish v1?' })
    expect(
      within(dialog).getByText('v1 becomes the version clients receive: none is published now.'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/stays in the history/)).not.toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: 'Ask for changes' }))
    dialog = await screen.findByRole('dialog', { name: 'Ask for changes' })
    expect(
      within(dialog).getByText(
        'v1 goes back to its authors as a draft. Nothing is published in the meantime.',
      ),
    ).toBeInTheDocument()
  })

  it('leaves withdrawing to the authors while an admin reviews the version', async () => {
    show()
    await screen.findByRole('button', { name: 'Ask for changes' })
    expect(screen.queryByRole('button', { name: 'Withdraw the proposal' })).not.toBeInTheDocument()
  })

  it('leaves A and R to the text while typing a line comment', async () => {
    const { sent } = show(
      review({
        files: review().files.map((file) => ({ ...file, seen: true })),
        can_approve: true,
        blockers: [],
        unseen: [],
      }),
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Comment on line 2' }))
    const field = screen.getByRole('textbox', { name: 'Comment on line 2' })
    fireEvent.keyDown(field, { key: 'a' })
    fireEvent.keyDown(field, { key: 'r' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    // With a modifier the key is someone else's shortcut.
    fireEvent.keyDown(document.body, { key: 'a', metaKey: true })
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
  })

  it('keeps A and R from the author, as their buttons are', async () => {
    me = sara.user_id
    const { sent } = show(review({ blockers: ['author'], can_approve: false }))
    const approve = await screen.findByRole('button', { name: 'Approve and publish v5' })
    expect(approve).toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByRole('button', { name: 'Ask for changes' })).not.toBeInTheDocument()
    fireEvent.keyDown(document.body, { key: 'a' })
    fireEvent.keyDown(document.body, { key: 'r' })
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(
      screen
        .getByText('You wrote this version: another admin of the project approves it.')
        .closest('p'),
    ).toHaveClass('text-danger-text')
  })

  it('keeps A from the author who is the only admin, saying a second one is needed', async () => {
    me = sara.user_id
    const { sent } = show(
      review({ blockers: ['author'], needs_another_admin: true, eligible_reviewers: [] }),
    )
    await screen.findByRole('button', { name: 'Approve and publish v5' })
    fireEvent.keyDown(document.body, { key: 'a' })
    expect(sent('POST', '/api/v1/skill-versions/v5/approve')).toEqual([])
    expect(
      screen.getByText(/no other admin can approve it\. Add a second admin/).closest('p'),
    ).toHaveClass('text-danger-text')
  })

  it('keeps the decision bar to a count of the files still to read', async () => {
    const paths = Array.from({ length: 12 }, (_, index) => `references/part-${index}.md`)
    show(
      review({
        files: paths.map((path) => ({
          path,
          status: 'added' as const,
          sha256: 'e'.repeat(64),
          old_sha256: null,
          binary: false,
          mime_type: 'text/plain',
          size: null,
          old_size: null,
          script: false,
          added: 1,
          removed: 0,
          diff: '@@ -0,0 +1 @@\n+Text\n',
          hints: [],
          seen: false,
        })),
        unseen: paths,
      }),
    )
    const decision = await screen.findByRole('region', { name: 'Your decision' })
    expect(
      within(decision).getByText(
        'Mark every changed file as read first: 12 are still to read, in the list of files.',
      ),
    ).toBeInTheDocument()
    expect(within(decision).queryByText(/references\/part-0\.md/)).not.toBeInTheDocument()
    const list = screen.getByRole('navigation', { name: 'Changed files' }).querySelector('ul')
    expect(list).toHaveClass('max-md:overflow-y-auto')
    expect(within(list!).getAllByRole('listitem')).toHaveLength(12)
  })

  it('opens no other decision while an approval is on its way', async () => {
    const read = review({
      files: review().files.map((file) => ({ ...file, seen: true })),
      can_approve: true,
      blockers: [],
      unseen: [],
    })
    const api = stubApi({
      'GET /api/v1/skills/s1': skill({ open_proposal: proposal() }),
      'GET /api/v1/skill-versions/v5/review': read,
      'POST /api/v1/skill-versions/v5/approve': () => new Promise(() => {}),
    })
    renderAt('/w/lume/p/ops/skills/s1/review', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve and publish v5' }))
    const dialog = await screen.findByRole('dialog', { name: 'Approve and publish v5?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve and publish v5' }))
    await waitFor(() =>
      expect(api.sent('POST', '/api/v1/skill-versions/v5/approve')).toHaveLength(1),
    )
    expect(screen.getByRole('button', { name: 'Ask for changes', hidden: true })).toBeDisabled()
    fireEvent.keyDown(document.body, { key: 'r' })
    expect(screen.queryByRole('dialog', { name: 'Ask for changes' })).not.toBeInTheDocument()
    expect(api.sent('POST', '/api/v1/skill-versions/v5/request-changes')).toEqual([])
  })

  it('shows the author why approval is not theirs', async () => {
    me = sara.user_id
    show(review({ blockers: ['author', 'unseen_files'] }))
    const approve = await screen.findByRole('button', { name: 'Approve and publish v5' })
    expect(approve).toHaveAttribute('aria-disabled', 'true')
    expect(
      screen.getByText('You wrote this version: another admin of the project approves it.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Read' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Withdraw the proposal' })).toBeInTheDocument()
  })

  it('says when no second admin exists', async () => {
    me = sara.user_id
    show(review({ blockers: ['author'], needs_another_admin: true, eligible_reviewers: [] }))
    expect(
      await screen.findByText(/no other admin can approve it\. Add a second admin/),
    ).toBeInTheDocument()
  })

  it('comments on a line of the proposed file', async () => {
    const { sent } = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Comment on line 2' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Comment on line 2' }), {
      target: { value: 'Add a timeout' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Comment' }))
    await waitFor(() =>
      expect(sent('POST', '/api/v1/skill-versions/v5/comments')).toEqual([
        { revision: 1, path: 'scripts/check_links.py', line: 2, body: 'Add a timeout' },
      ]),
    )
  })

  it('shows a rename, and keeps comments of an earlier revision off the new lines', async () => {
    show(
      review({
        version: proposal({ revision: 2 }),
        name: 'Client release notes',
        comments: [
          {
            id: 'c0',
            version_id: 'v5',
            revision: 1,
            path: 'scripts/check_links.py',
            line: 2,
            body: 'Old remark',
            author: davide,
            created_at: '2026-11-26T11:00:00Z',
          },
        ],
      }),
    )
    expect(
      await screen.findByText('Renames it from “Release notes” to “Client release notes”'),
    ).toBeInTheDocument()
    expect(screen.getByText('line 2 of revision 1')).toBeInTheDocument()
    expect(screen.getByText('Old remark')).toBeInTheDocument()
  })

  it('lets a viewer read the review without commenting or withdrawing', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill({ role: 'viewer', open_proposal: proposal() }),
      'GET /api/v1/skill-versions/v5/review': review({ blockers: ['not_admin'] }),
    })
    renderAt('/w/lume/p/ops/skills/s1/review', routes)
    expect(await screen.findByRole('heading', { name: 'v5 to approve' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Comment on line 2' })).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /Comment on the whole file/ }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Withdraw the proposal' })).not.toBeInTheDocument()
  })

  it('keeps comments on a file the new revision no longer changes', async () => {
    show(
      review({
        version: proposal({ revision: 2 }),
        comments: [
          {
            id: 'c0',
            version_id: 'v5',
            revision: 1,
            path: 'scripts/dropped.py',
            line: 3,
            body: 'Why is this here?',
            author: davide,
            created_at: '2026-11-26T11:00:00Z',
          },
        ],
      }),
    )
    const loose = await screen.findByRole('region', {
      name: 'Comments on files this revision no longer changes',
    })
    expect(within(loose).getByText('scripts/dropped.py')).toBeInTheDocument()
    expect(within(loose).getByText('Why is this here?')).toBeInTheDocument()
    expect(within(loose).getByText('line 3 of revision 1')).toBeInTheDocument()
  })

  it('shows an image as its size, without a diff', async () => {
    show(
      review({
        files: [
          {
            path: 'assets/logo.png',
            status: 'added' as const,
            sha256: 'e'.repeat(64),
            old_sha256: null,
            binary: true,
            mime_type: 'image/png',
            size: 3072,
            old_size: null,
            script: false,
            added: 0,
            removed: 0,
            diff: '',
            hints: [],
            seen: false,
          },
        ],
        unseen: ['assets/logo.png'],
      }),
    )
    const file = await screen.findByRole('region', { name: 'assets/logo.png' })
    expect(within(file).getByText('Image, 3 KB')).toBeInTheDocument()
    expect(within(file).queryByRole('table')).toBeNull()
  })
})
