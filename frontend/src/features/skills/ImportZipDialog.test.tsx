import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { project, renderAt, skill, stubApi } from './fixtures'
import { SkillLayout } from './SkillLayout'
import { SkillsPage } from './SkillsPage'

vi.mock('@/api/hooks', async (original) => ({
  ...(await original<typeof import('@/api/hooks')>()),
  useLevels: () => ({ data: [] }),
  useProjects: () => ({ data: [project], isPending: false }),
}))

const listPath = `/api/v1/projects/${project.id}/skills`
const importPath = `${listPath}/import`

function zip(name = 'release-notes.zip') {
  return new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], name, { type: 'application/zip' })
}

function choose(file: File) {
  fireEvent.change(screen.getByLabelText(/^(Zip file|File ZIP)$/), { target: { files: [file] } })
}

const refused = Response.json(
  {
    detail: 'The zip cannot be imported as a skill',
    code: 'skill.import_invalid',
    params: {
      errors: [
        {
          code: 'skill.archive_path_unsafe',
          detail: 'A path in the zip is absolute',
          path: '../escape.sh',
        },
        {
          code: 'skill.file_too_large',
          detail: 'A file of a skill is at most 100 KB',
          path: 'release-notes/references/big.md',
          limit: 102400,
        },
        { code: 'skill.something_new', detail: 'A rule this page does not know', path: null },
      ],
    },
  },
  { status: 422 },
)

afterEach(async () => {
  cleanup()
  await i18n.changeLanguage('en')
})

describe('importing a skill from a zip', () => {
  it('turns a zip into a new draft from the empty list', async () => {
    const { sent } = stubApi({
      [`GET ${listPath}`]: [],
      [`POST ${importPath}`]: {
        ...skill({ id: 's9', name: 'Release notes' }),
        skipped: ['__pycache__/a.pyc'],
      },
    })
    const { router } = renderAt('/w/lume/p/ops/skills', [
      { path: '/w/:workspace/p/:project/skills', Component: SkillsPage },
      { path: '/w/:workspace/p/:project/skills/:skillId', Component: () => <p>opened</p> },
    ])
    fireEvent.click(await screen.findByRole('button', { name: 'Import a zip' }))
    const dialog = screen.getByRole('dialog', { name: 'Import a skill from a zip' })
    // Nothing chosen yet: the dialog says what is missing, on the picker, instead of sending.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import as draft' }))
    const picker = within(dialog).getByRole('button', { name: 'Choose a zip' })
    expect(picker).toHaveFocus()
    expect(picker).toHaveAccessibleDescription('Choose the zip to import.')
    expect(screen.getByLabelText('Zip file')).toHaveAttribute('aria-invalid', 'true')

    choose(zip())
    expect(within(dialog).getByText('release-notes.zip')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Import as draft' }))
    expect(await screen.findByText('opened')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/w/lume/p/ops/skills/s9')
    expect(screen.getByText('“Release notes” imported as a draft')).toBeInTheDocument()
    expect(screen.getByText('Left out of the import: __pycache__/a.pyc')).toBeInTheDocument()
    const [form] = sent('POST', importPath) as string[]
    // The test environment drops the name and bytes of a file in a form: the part is there.
    expect(form).toMatch(/name="file"; filename="[^"]+"\r\nContent-Type: application\/zip/)
  })

  it('lists every problem of a refused zip with its path, in Italian too', async () => {
    await i18n.changeLanguage('it')
    stubApi({ [`GET ${listPath}`]: [], [`POST ${importPath}`]: refused })
    renderAt('/w/lume/p/ops/skills', [
      { path: '/w/:workspace/p/:project/skills', Component: SkillsPage },
    ])
    fireEvent.click(await screen.findByRole('button', { name: 'Importa uno ZIP' }))
    choose(zip())
    fireEvent.click(screen.getByRole('button', { name: 'Importa come bozza' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Lo ZIP non si può importare')
    const items = within(within(alert).getByRole('list', { name: 'Problemi dello ZIP' }))
      .getAllByRole('listitem')
      .map((item) => item.textContent)
    expect(items).toEqual([
      '../escape.shIl percorso esce dalla cartella della skill: è assoluto, risale con .. o usa una barra rovesciata.',
      'release-notes/references/big.mdUn file è troppo grande: 100 KB per il testo, 512 KB per un’immagine.',
      // A rule this page does not know yet: the server's own sentence.
      'A rule this page does not know',
    ])
    // Another zip starts over.
    choose(zip('fixed.zip'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('offers the import beside a new skill once the project has some', async () => {
    stubApi({ [`GET ${listPath}`]: [skill()] })
    renderAt('/w/lume/p/ops/skills', [
      { path: '/w/:workspace/p/:project/skills', Component: SkillsPage },
    ])
    expect(await screen.findByRole('button', { name: 'Import a zip' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New skill' })).toBeInTheDocument()
  })

  it('replaces the draft of a skill from its menu, from the revision on screen', async () => {
    const { sent } = stubApi({
      'GET /api/v1/skills/s1': skill(),
      'GET /api/v1/skills/s1/versions': [],
      'POST /api/v1/skills/s1/import': { ...skill({ draft_revision: 4 }), skipped: [] },
    })
    renderAt('/w/lume/p/ops/skills/s1', [
      {
        path: '/w/:workspace/p/:project/skills/:skillId',
        Component: SkillLayout,
        children: [{ index: true, Component: () => <p>draft</p> }],
      },
    ])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'More for this skill' }))
    await user.click(screen.getByRole('menuitem', { name: 'Import new version from zip' }))
    const dialog = screen.getByRole('dialog', { name: 'Import a new version from a zip' })
    expect(within(dialog).getByText(/The zip replaces the draft/)).toBeInTheDocument()
    choose(zip())
    await user.click(within(dialog).getByRole('button', { name: 'Import as draft' }))
    await waitFor(() =>
      expect(
        screen.getByText(
          'The draft now holds the zip: choose “Propose for review” when it is ready',
        ),
      ).toBeInTheDocument(),
    )
    const [form] = sent('POST', '/api/v1/skills/s1/import') as string[]
    expect(form).toMatch(/name="expected_revision"\r\n\r\n3\r\n/)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('sends an import once, and holds the dialog until it is answered', async () => {
    let answer: (response: Response) => void = () => {}
    const { calls } = stubApi({
      [`GET ${listPath}`]: [],
      [`POST ${importPath}`]: () => new Promise<Response>((resolve) => (answer = resolve)),
    })
    renderAt('/w/lume/p/ops/skills', [
      { path: '/w/:workspace/p/:project/skills', Component: SkillsPage },
      { path: '/w/:workspace/p/:project/skills/:skillId', Component: () => <p>opened</p> },
    ])
    fireEvent.click(await screen.findByRole('button', { name: 'Import a zip' }))
    choose(zip())
    const submit = screen.getByRole('button', { name: 'Import as draft' })
    // Twice before anything renders: sent once.
    fireEvent.click(submit)
    fireEvent.click(submit)
    await waitFor(() => expect(submit).toHaveAttribute('aria-busy', 'true'))
    expect(screen.getByRole('button', { name: 'Choose another zip' })).toBeDisabled()
    fireEvent.click(submit)
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    answer(Response.json({ ...skill({ id: 's9' }), skipped: [] }))
    expect(await screen.findByText('opened')).toBeInTheDocument()
    expect(calls.filter((request) => request.method === 'POST')).toHaveLength(1)
  })

  it('gives the whole skill way to not found when it is no longer readable', async () => {
    stubApi({
      'GET /api/v1/skills/s1': skill(),
      'POST /api/v1/skills/s1/import': Response.json(
        { detail: 'Skill not found', code: 'skill.not_found' },
        { status: 404 },
      ),
    })
    renderAt('/w/lume/p/ops/skills/s1', [
      {
        path: '/w/:workspace/p/:project/skills/:skillId',
        Component: SkillLayout,
        children: [{ index: true, Component: () => <p>draft</p> }],
      },
    ])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'More for this skill' }))
    await user.click(screen.getByRole('menuitem', { name: 'Import new version from zip' }))
    choose(zip())
    await user.click(screen.getByRole('button', { name: 'Import as draft' }))
    expect(
      await screen.findByRole('heading', { name: 'It does not exist, or you cannot open it' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Release notes')).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
