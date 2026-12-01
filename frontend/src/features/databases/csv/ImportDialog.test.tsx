import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ImportDialog from './ImportDialog'

const post = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', async (original) => ({
  ...(await original<typeof import('@/api/client')>()),
  api: { POST: post },
}))
vi.mock('../context', () => ({
  useDatabaseContext: () => ({
    database: {
      id: 'db',
      properties: [
        { id: 'owner', name: 'Owner', type: 'person' },
        { id: 'score', name: 'Score', type: 'number' },
      ],
    },
    members: [
      { user_id: 'one', name: 'Rossi, Andrea', email: 'one@example.com' },
      // Whom the server matched, however the name is written.
      { user_id: 'two', name: 'ROSSI, Andrea', email: 'two@example.com' },
      { user_id: 'maya', name: 'Maya Chen', email: 'maya@example.com' },
    ],
  }),
}))

beforeEach(() => {
  // Plain HTTP on a LAN address has no randomUUID.
  vi.stubGlobal('crypto', { ...globalThis.crypto, randomUUID: undefined })
})
afterEach(() => vi.unstubAllGlobals())

it.each(['skip', 'correct', 'choose'])(
  'explains a blocking column in Italian and allows import after %s',
  async (resolution) => {
    await i18n.changeLanguage('it')
    const user = userEvent.setup()
    const close = vi.fn()
    post.mockImplementation(async (_url, { body }) => {
      const skipped = body.mapping.Owner === null
      const blocked =
        !skipped && body.csv.includes('Rossi, Andrea') && !body.people['Rossi, Andrea']
      return {
        data: {
          rows: 1,
          created: body.dry_run ? 0 : 1,
          columns: [
            {
              name: 'Owner',
              action: skipped ? 'skip' : 'map',
              property_id: skipped ? null : 'owner',
              type: skipped ? null : 'person',
              invalid: blocked ? 1 : 0,
              new_options: [],
              blocking_reason: blocked
                ? {
                    code: 'database_property.ambiguous_person',
                    detail: 'English detail',
                    params: { name: 'Rossi, Andrea' },
                  }
                : null,
              ambiguous_people: blocked
                ? [{ name: 'Rossi, Andrea', user_ids: ['one', 'two'] }]
                : [],
            },
            {
              name: 'Score',
              action: 'map',
              property_id: 'score',
              type: 'number',
              invalid: 1,
              new_options: [],
              blocking_reason: null,
              ambiguous_people: [],
            },
          ],
        },
        response: { ok: true },
      }
    })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ImportDialog onClose={close} />
      </QueryClientProvider>,
    )
    const csv = (person: string) =>
      new File(['Owner,Score\n"' + person + '",invalid'], 'data.csv', { type: 'text/csv' })
    const input = screen.getByLabelText('Scegli un file CSV')
    await user.upload(input, csv('Rossi, Andrea'))
    const submit = await screen.findByRole('button', { name: 'Importa 1 riga' })
    expect(submit).toBeDisabled()
    expect(screen.getByText(/Più persone si chiamano «Rossi, Andrea»/)).toBeVisible()
    await user.click(submit)
    expect(post).toHaveBeenCalledTimes(1)
    const choose = screen.getByRole('combobox', { name: 'Scegli chi è «Rossi, Andrea»' })
    expect(
      Array.from(choose.querySelectorAll('option:not([disabled])'), (option) => option.textContent),
    ).toEqual(['Rossi, Andrea (one@example.com)', 'ROSSI, Andrea (two@example.com)'])
    if (resolution === 'choose') {
      await user.selectOptions(choose, 'two')
    } else if (resolution === 'skip') {
      await user.selectOptions(
        screen.getByRole('combobox', { name: 'Proprietà per Owner' }),
        'Escludi',
      )
    } else {
      // The corrected file has the same name and byte length as the original.
      await user.upload(input, csv('a@example.com'))
    }
    await waitFor(() => expect(submit).toBeEnabled())
    expect(screen.getByText('1 cella non si può leggere e resta vuota')).toBeVisible()
    await user.click(submit)
    await waitFor(() => expect(close).toHaveBeenCalledOnce())
    expect(post.mock.lastCall?.[1].body).toMatchObject({
      dry_run: false,
      mapping: resolution === 'skip' ? { Owner: null } : {},
      people: resolution === 'choose' ? { 'Rossi, Andrea': 'two' } : {},
    })
  },
)

it('previews the second file when the dialog is reopened while the first preview runs', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  post.mockReset()
  post.mockImplementationOnce(() => new Promise(() => undefined))
  post.mockResolvedValue({
    data: { rows: 2, created: 0, columns: [] },
    response: { ok: true },
  })
  const client = new QueryClient()
  const open = () =>
    render(
      <QueryClientProvider client={client}>
        <ImportDialog onClose={() => undefined} />
      </QueryClientProvider>,
    )
  const first = open()
  await user.upload(
    screen.getByLabelText('Choose a CSV file'),
    new File(['Owner\nfirst'], 'first.csv', { type: 'text/csv' }),
  )
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1))
  first.unmount()
  open()
  await user.upload(
    screen.getByLabelText('Choose a CSV file'),
    new File(['Owner\nsecond'], 'second.csv', { type: 'text/csv' }),
  )
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  expect(post.mock.lastCall?.[1].body.csv).toContain('second')
})

it('asks again when the person chosen no longer has the name at import', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  post.mockReset()
  let renamed = false
  const column = (blocked: string | null, ids: string[]) => ({
    name: 'Owner',
    action: 'map',
    property_id: 'owner',
    type: 'person',
    invalid: blocked ? 1 : 0,
    new_options: [],
    blocking_reason: blocked
      ? { code: blocked, detail: 'English detail', params: { name: 'Rossi, Andrea' } }
      : null,
    ambiguous_people: blocked ? [{ name: 'Rossi, Andrea', user_ids: ids }] : [],
  })
  post.mockImplementation(async (_url, { body }) => {
    const chosen = body.people['Rossi, Andrea']
    if (!body.dry_run) {
      // Between the preview and the import, the one chosen renames.
      renamed = true
      return {
        error: {
          code: 'database_property.person_choice_changed',
          detail: 'English detail',
          params: { name: 'Rossi, Andrea' },
        },
        response: new Response(null, { status: 422 }),
      }
    }
    const blocked = !chosen
      ? 'database_property.ambiguous_person'
      : renamed && chosen === 'two'
        ? 'database_property.person_choice_changed'
        : null
    return {
      data: { rows: 1, created: 0, columns: [column(blocked, renamed ? ['one'] : ['one', 'two'])] },
      response: { ok: true },
    }
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ImportDialog onClose={vi.fn()} />
    </QueryClientProvider>,
  )
  await user.upload(
    screen.getByLabelText('Choose a CSV file'),
    new File(['Owner\n"Rossi, Andrea"'], 'data.csv', { type: 'text/csv' }),
  )
  await user.selectOptions(
    await screen.findByRole('combobox', { name: 'Choose who “Rossi, Andrea” is' }),
    'two',
  )
  const submit = screen.getByRole('button', { name: 'Import 1 row' })
  await waitFor(() => expect(submit).toBeEnabled())
  await user.click(submit)

  // The preview is read again: only the one who still has the name is offered, nothing chosen.
  expect(
    await screen.findAllByText(/The person chosen for “Rossi, Andrea” doesn’t have that name/),
  ).not.toHaveLength(0)
  const choose = await screen.findByRole('combobox', { name: 'Choose who “Rossi, Andrea” is' })
  await waitFor(() =>
    expect(
      Array.from(
        choose.querySelectorAll<HTMLOptionElement>('option:not([disabled])'),
        (option) => option.value,
      ),
    ).toEqual(['one']),
  )
  expect(choose).toHaveValue('')
  expect(submit).toBeDisabled()
})
