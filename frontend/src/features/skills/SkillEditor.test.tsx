import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { QueryClient } from '@tanstack/react-query'
import { clearSessionData } from '@/api/session'
import i18n from '@/i18n'
import { skillKeys } from './api'
import { project, renderAt, skill, stubApi } from './fixtures'
import { SkillEditor } from './SkillEditor'
import { SkillLayout } from './SkillLayout'

let role = 'admin'
vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [] }),
  useProjects: () => ({ data: [{ ...project, role }], isPending: false }),
}))

const routes = [
  {
    path: '/w/:workspace/p/:project/skills/:skillId',
    Component: SkillLayout,
    children: [{ index: true, Component: SkillEditor }],
  },
  { path: '/w/:workspace/p/:project/skills/:skillId/review', Component: () => <p>review</p> },
  { path: '/w/:workspace/p/:project/skills/:skillId/versions', Component: () => <p>versions</p> },
]

afterEach(async () => {
  cleanup()
  role = 'admin'
  vi.useRealTimers()
  await i18n.changeLanguage('en')
})

describe('the skill editor', () => {
  it('saves the draft after a pause, from the revision it started at', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': skill({ draft_revision: 4, description: 'Use it for briefs.' }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    const field = await screen.findByLabelText('When to use it')
    fireEvent.change(field, { target: { value: 'Use it for briefs.' } })
    expect(screen.getByRole('status')).toHaveTextContent('Unsaved changes')
    await waitFor(
      () => expect(screen.getByRole('status')).toHaveTextContent('Saved in the draft'),
      {
        timeout: 3000,
      },
    )
    expect(sent('PATCH', '/api/v1/skills/s1')).toEqual([
      { description: 'Use it for briefs.', expected_revision: 3 },
    ])
  })

  it('keeps every keystroke of a long run of typing', async () => {
    stubApi({ 'GET /api/v1/skills/s1': skill() })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    const field = await screen.findByLabelText('When to use it')
    const typed = 'Use it whenever a brief is missing tickets. '.repeat(3)
    // Keystrokes as the browser sends them, each its own event outside of act.
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    const scope = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    const actEnvironment = scope.IS_REACT_ACT_ENVIRONMENT
    scope.IS_REACT_ACT_ENVIRONMENT = false
    try {
      let value = ''
      for (const letter of typed) {
        value += letter
        setValue.call(field, value)
        field.dispatchEvent(new Event('input', { bubbles: true }))
      }
    } finally {
      scope.IS_REACT_ACT_ENVIRONMENT = actEnvironment
    }
    await waitFor(() => expect(field).toHaveValue(typed))
  })

  it('saves what is still waiting when someone leaves for another tab', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': skill({ draft_revision: 4, description: 'Use it for briefs.' }),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.change(await screen.findByLabelText('When to use it'), {
      target: { value: 'Use it for briefs.' },
    })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    await waitFor(() =>
      expect(sent('PATCH', '/api/v1/skills/s1')).toEqual([
        { description: 'Use it for briefs.', expected_revision: 3 },
      ]),
    )
  })

  it('saves a change typed back while a save was on its way, before leaving', async () => {
    let answer: (value: Response) => void = () => {}
    let patches = 0
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': () => {
        patches += 1
        if (patches > 1) return skill({ draft_revision: 5 })
        return new Promise<Response>((resolve) => {
          answer = resolve
        })
      },
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    const field = await screen.findByLabelText('When to use it')
    const before = (field as HTMLTextAreaElement).value
    fireEvent.change(field, { target: { value: 'Changed.' } })
    await waitFor(() => expect(patches).toBe(1), { timeout: 3000 })
    fireEvent.change(field, { target: { value: before } })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    answer(Response.json(skill({ draft_revision: 4, description: 'Changed.' })))
    await waitFor(() =>
      expect(sent('PATCH', '/api/v1/skills/s1')).toEqual([
        { description: 'Changed.', expected_revision: 3 },
        { description: before, expected_revision: 4 },
      ]),
    )
  })

  it('keeps edits whose save hit a conflict on leaving, with the conflict', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': () =>
        Response.json({ detail: 'Conflict', code: 'skill.draft_conflict' }, { status: 409 }),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.change(await screen.findByLabelText('When to use it'), {
      target: { value: 'Use it for briefs.' },
    })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    await waitFor(() => expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1))
    await act(() => router.navigate('/w/lume/p/ops/skills/s1'))
    expect(await screen.findByLabelText('When to use it')).toHaveValue('Use it for briefs.')
    expect(screen.getByRole('status')).toHaveTextContent('Someone else saved this draft')
    expect(screen.getByRole('button', { name: 'Load the latest draft' })).toBeInTheDocument()
  })

  it('takes a newer draft read in the background while the form is clean', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': skill({ draft_revision: 6, description: 'Mine.' }),
    })
    const { client } = renderAt('/w/lume/p/ops/skills/s1', routes)
    await screen.findByLabelText('When to use it')
    act(() => {
      client.setQueryData(
        skillKeys.skill('s1'),
        skill({ draft_revision: 5, description: 'Saved by Davide.' }),
      )
    })
    await waitFor(() =>
      expect(screen.getByLabelText('When to use it')).toHaveValue('Saved by Davide.'),
    )
    expect(screen.getByRole('status')).toHaveTextContent('Saved in the draft')
    fireEvent.change(screen.getByLabelText('When to use it'), { target: { value: 'Mine.' } })
    await waitFor(() => expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1), {
      timeout: 3000,
    })
    expect(sent('PATCH', '/api/v1/skills/s1')).toEqual([
      { description: 'Mine.', expected_revision: 5 },
    ])
  })

  it('keeps edits in progress over a newer draft, as a conflict, until they are discarded', async () => {
    let newer = false
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': () =>
        newer ? skill({ draft_revision: 5, description: 'Saved by Davide.' }) : skill(),
    })
    const { client } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.change(await screen.findByLabelText('When to use it'), {
      target: { value: 'Use it for briefs.' },
    })
    newer = true
    act(() => {
      client.setQueryData(
        skillKeys.skill('s1'),
        skill({ draft_revision: 5, description: 'Saved by Davide.' }),
      )
    })
    expect(await screen.findByRole('button', { name: 'Load the latest draft' })).toBeInTheDocument()
    expect(screen.getByLabelText('When to use it')).toHaveValue('Use it for briefs.')
    expect(screen.getByRole('status')).toHaveTextContent('Someone else saved this draft')

    fireEvent.click(screen.getByRole('button', { name: 'Load the latest draft' }))
    await waitFor(() =>
      expect(screen.getByLabelText('When to use it')).toHaveValue('Saved by Davide.'),
    )
    expect(screen.getByRole('status')).toHaveTextContent('Saved in the draft')
    expect(sent('PATCH', '/api/v1/skills/s1')).toEqual([])
  })

  it('brings back edits a network failure kept from saving, and saves them on retry', async () => {
    let down = true
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': () =>
        down
          ? Response.json({ detail: 'Unavailable' }, { status: 503 })
          : skill({ draft_revision: 4, description: 'Use it for briefs.' }),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.change(await screen.findByLabelText('When to use it'), {
      target: { value: 'Use it for briefs.' },
    })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    await waitFor(() => expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1))
    await act(() => router.navigate('/w/lume/p/ops/skills/s1'))
    expect(await screen.findByLabelText('When to use it')).toHaveValue('Use it for briefs.')
    expect(screen.getByRole('status')).toHaveTextContent('Not saved')
    down = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Saved in the draft'))
    expect(sent('PATCH', '/api/v1/skills/s1').at(-1)).toEqual({
      description: 'Use it for briefs.',
      expected_revision: 3,
    })
  })

  it('forgets edits whose save failed once the session ended, for the next account', async () => {
    let session: QueryClient | null = null
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      // The answer that ends the session clears it before the save hears of the failure.
      'PATCH /api/v1/skills/s1': () => {
        clearSessionData(session!)
        return Response.json({ detail: 'Sign in', code: 'auth.session_required' }, { status: 401 })
      },
    })
    const { router, client } = renderAt('/w/lume/p/ops/skills/s1', routes)
    session = client
    const field = await screen.findByLabelText('When to use it')
    const saved = (field as HTMLTextAreaElement).value
    fireEvent.change(field, { target: { value: 'Use it for briefs.' } })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    await waitFor(() => expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1))
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
    await act(() => router.navigate('/w/lume/p/ops/skills/s1'))
    expect(await screen.findByLabelText('When to use it')).toHaveValue(saved)
    expect(screen.getByRole('status')).toHaveTextContent('Saved in the draft')
  })

  it('shows a viewer the saved draft, without retrying the save their edits failed', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'PATCH /api/v1/skills/s1': Response.json({ detail: 'Unavailable' }, { status: 503 }),
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    const field = await screen.findByLabelText('When to use it')
    const saved = (field as HTMLTextAreaElement).value
    fireEvent.change(field, { target: { value: 'Use it for briefs.' } })
    await act(() => router.navigate('/w/lume/p/ops/skills/s1/versions'))
    await waitFor(() => expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1))
    role = 'viewer'
    await act(() => router.navigate('/w/lume/p/ops/skills/s1'))
    expect(await screen.findByLabelText('When to use it')).toHaveValue(saved)
    expect(screen.getByRole('status')).toHaveTextContent('You can read this draft.')
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    expect(sent('PATCH', '/api/v1/skills/s1')).toHaveLength(1)
  })

  it('keeps a blank name out of the save and blocks the proposal on it', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({ has_unproposed_changes: true }),
      'PATCH /api/v1/skills/s1': skill({ draft_revision: 4, body: 'New steps.' }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: ' ' } })
    expect(screen.getAllByText('The skill has no name.').length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: 'Propose for review' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The skill has no name.')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([])
  })

  it('lists what blocks a proposal instead of sending it', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({
        has_unproposed_changes: true,
        description: '',
        issues: [
          { code: 'description.missing', severity: 'error', path: null },
          { code: 'script.not_mentioned', severity: 'warning', path: 'scripts/other.py' },
        ],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('Fix these before proposing')).toBeInTheDocument()
    expect(
      within(alert).getByText(
        '“When to use it” is empty: agents would never know when to open it.',
      ),
    ).toBeInTheDocument()
    expect(
      within(alert).getByText('scripts/other.py is a script that the instructions never mention.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([])
  })

  it('blocks a proposal under an agent name Windows reads as a device, and says what to do', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({
        slug: 'con',
        has_unproposed_changes: true,
        issues: [{ code: 'slug.unportable', severity: 'error', path: null }],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Duplicate the skill: the copy gets another agent name and needs its own approval.',
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([])
  })

  it('proposes a valid draft with a note and opens its review', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({ has_unproposed_changes: true }),
      'POST /api/v1/skills/s1/propose': {},
    })
    const { router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText(/What changes/), {
      target: { value: 'Checks links' },
    })
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Propose' }))
    })
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/s1/review'),
    )
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([
      { expected_revision: 3, note: 'Checks links' },
    ])
  })

  it('shows a warning saved while the proposal dialog was open before proposing', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({ has_unproposed_changes: true }),
      'POST /api/v1/skills/s1/propose': {},
    })
    const { client, router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    const dialog = await screen.findByRole('dialog')
    act(() => {
      client.setQueryData(
        skillKeys.skill('s1'),
        skill({
          has_unproposed_changes: true,
          draft_revision: 5,
          issues: [{ code: 'script.not_mentioned', severity: 'warning', path: 'scripts/new.py' }],
        }),
      )
    })
    // The cache tells its readers on the next turn.
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Propose' }))
    })
    expect(
      await within(dialog).findByText(
        'scripts/new.py is a script that the instructions never mention.',
      ),
    ).toBeInTheDocument()
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([])
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Propose' }))
    })
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/s1/review'),
    )
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([{ expected_revision: 5, note: '' }])
  })

  it('asks again when the draft was saved while the proposal dialog was open', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill({ has_unproposed_changes: true }),
      'POST /api/v1/skills/s1/propose': {},
    })
    const { client, router } = renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    const dialog = await screen.findByRole('dialog')
    act(() => {
      client.setQueryData(
        skillKeys.skill('s1'),
        skill({ has_unproposed_changes: true, draft_revision: 5, body: 'Run it twice.' }),
      )
    })
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Propose' }))
    })
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'The draft was saved again while this was open and is now draft revision 5.',
    )
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([])
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Propose' }))
    })
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/s1/review'),
    )
    expect(sent('POST', '/api/v1/skills/s1/propose')).toEqual([{ expected_revision: 5, note: '' }])
  })

  it('leaves a deleted script out of the scripts the proposal says will run', async () => {
    const removed = {
      path: 'scripts/check.py',
      status: 'removed' as const,
      sha256: null,
      old_sha256: 'c'.repeat(64),
      binary: false,
      mime_type: 'text/plain',
      size: null,
      old_size: null,
      image: null,
      old_image: null,
      script: true,
      added: 0,
      removed: 1,
      diff: '@@ -1 +0,0 @@\n-print(1)\n',
      hints: [],
    }
    stubApi({
      'GET /api/v1/skills/s1': skill({
        has_unproposed_changes: true,
        files: [],
        file_changes: [skill().file_changes[0]!, removed],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: 'Propose for review' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByText(/script change/)).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/One script changes/)).not.toBeInTheDocument()
  })

  it('marks a script in coral and says when the instructions never mention it', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill({ body: 'No mention here.' }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    expect(await screen.findByRole('button', { name: 'Propose for review' })).toBeDisabled()
    expect(
      screen.getByText(
        'The draft is the published version: change something to propose a new one.',
      ),
    ).toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: /scripts\/check\.py/ }))
    expect(screen.getByText('Code that will run')).toHaveClass('text-accent-text')
    expect(
      screen.getByText('scripts/check.py is a script that the instructions never mention.'),
    ).toBeInTheDocument()
  })

  it('takes a file from the computer through a styled button and names it', async () => {
    stubApi({ 'GET /api/v1/skills/s1': skill() })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click((await screen.findAllByRole('button', { name: 'Add a file' }))[0]!)
    const dialog = await screen.findByRole('dialog')
    // The keyboard reaches it through the button only.
    expect(within(dialog).getByLabelText('Choose a file')).toHaveAttribute('tabindex', '-1')
    const upload = new File(['# Tone'], 'tone.md', { type: 'text/markdown' })
    fireEvent.change(within(dialog).getByLabelText('Choose a file'), {
      target: { files: [upload] },
    })
    expect(await within(dialog).findByText('tone.md')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Choose another file' })).toBeInTheDocument()
    expect(within(dialog).getByPlaceholderText('scripts/check.py')).toHaveValue('tone.md')
  })

  it('shows an image file as a preview, not a text field', async () => {
    const uri = 'data:image/png;base64,iVBORw0KGgo='
    stubApi({
      'GET /api/v1/skills/s1': skill({
        files: [
          {
            path: 'assets/logo.png',
            content: uri,
            sha256: 'f'.repeat(64),
            size: 2048,
            script: false,
            binary: true,
            mime_type: 'image/png',
          },
        ],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: /logo\.png/ }))
    expect(await screen.findByRole('img', { name: 'assets/logo.png' })).toHaveAttribute('src', uri)
    expect(screen.getByText('Image, 1 KB')).toBeInTheDocument()
    expect(screen.queryByLabelText('Content of assets/logo.png')).toBeNull()
  })
  it('keeps a text file that starts like an image data URI editable', async () => {
    const text = 'data:image/png;base64,iVBORw0KGgo='
    stubApi({
      'GET /api/v1/skills/s1': skill({
        files: [
          {
            path: 'notes.txt',
            content: text,
            sha256: 'f'.repeat(64),
            size: text.length,
            script: false,
            binary: false,
            mime_type: 'text/plain',
          },
        ],
      }),
    })
    renderAt('/w/lume/p/ops/skills/s1', routes)
    fireEvent.click(await screen.findByRole('button', { name: /notes\.txt/ }))
    expect(await screen.findByLabelText('Content of notes.txt')).toHaveValue(text)
    expect(screen.queryByRole('img')).toBeNull()
  })
})
