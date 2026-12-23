import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import i18n from '@/i18n'

let PublicFormPage: typeof import('./FormPages').PublicFormPage
const fetchMock = vi.fn<(request: Request) => Promise<Response>>()

beforeAll(async () => {
  vi.stubGlobal('fetch', fetchMock)
  PublicFormPage = (await import('./FormPages')).PublicFormPage
  await i18n.changeLanguage('en')
})
afterAll(() => vi.unstubAllGlobals())

const content = {
  title: 'Feedback',
  description: '<img src=x onerror=alert(1)>',
  appearance: { palette: 'pine', font_pair: 'syna' },
  fields: [
    {
      id: 'title',
      type: 'title',
      label: 'Subject',
      help_text: 'A short title',
      required: true,
      default: null,
      choices: [],
      show_when: null,
    },
    {
      id: 'choice',
      type: 'select',
      label: 'Kind',
      help_text: '',
      required: false,
      default: 'question',
      choices: [{ id: 'question', name: 'Question' }],
      show_when: null,
    },
  ],
}

function open() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/share/form/a-token']}>
        <Routes>
          <Route path="/share/form/:token" element={<PublicFormPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it('uses only anonymous form endpoints and renders the description and receipt as text', async () => {
  const user = userEvent.setup()
  const confirmation = '<strong>Thanks</strong>'
  fetchMock.mockReset().mockResolvedValueOnce(Response.json(content))
  fetchMock.mockImplementationOnce(async (request) => {
    expect(await request.json()).toEqual({ values: { title: 'An anonymous response' } })
    return Response.json({ confirmation, redirect_url: null }, { status: 201 })
  })
  open()
  expect(await screen.findByRole('heading', { name: 'Feedback' })).toBeVisible()
  expect(screen.getByText(content.description)).toBeVisible()
  expect(document.querySelector('img[src="x"]')).toBeNull()
  expect(screen.getByRole('combobox', { name: 'Kind' })).toHaveValue('question')
  await user.type(screen.getByRole('textbox', { name: 'Subject' }), 'An anonymous response')
  await user.click(screen.getByRole('button', { name: 'Submit response' }))
  expect(await screen.findByRole('status')).toHaveTextContent(confirmation)
  expect(document.querySelector('strong')).toBeNull()
  expect(
    fetchMock.mock.calls.map(([request]) => [new URL(request.url).pathname, request.credentials]),
  ).toEqual([
    ['/api/v1/public/forms/a-token', 'omit'],
    ['/api/v1/public/forms/a-token/submissions', 'omit'],
  ])
})

it('shows a closed or revoked form without a submit button', async () => {
  fetchMock
    .mockReset()
    .mockResolvedValueOnce(Response.json({ code: 'public_link.not_found' }, { status: 404 }))
  open()
  expect(await screen.findByRole('heading', { name: 'Form unavailable' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Submit response' })).toBeNull()
})
