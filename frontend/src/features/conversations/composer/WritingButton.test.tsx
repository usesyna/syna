import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { WritingButton } from './WritingButton'

vi.mock('../message/MessageBody', () => ({ MessageBody: ({ body }: { body: string }) => body }))

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

function show(answer: object) {
  const sent: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockImplementation(async (input) => {
      sent.push(await (input as Request).json())
      return Response.json(answer)
    }),
  )
  const replace = vi.fn()
  const draft = { text: 'thx' }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <WritingButton
          conversationId="c1"
          me="u1"
          disabled={false}
          read={() => draft.text}
          replace={replace}
        />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { sent, replace, draft }
}

it('proposes the text in another tone and changes it only when asked to', async () => {
  const { sent, replace } = show({ state: 'ready', text: 'Thank you' })
  await userEvent.click(screen.getByRole('button', { name: 'Improve the text' }))
  await userEvent.click(screen.getByRole('button', { name: 'More formal' }))
  expect(await screen.findByText('Thank you')).toBeVisible()
  expect(sent).toEqual([{ action: 'formal', text: 'thx' }])
  expect(replace).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Replace' }))
  expect(replace).toHaveBeenCalledWith('Thank you')
})

it('takes a request in the words of the person, and says when nothing can be sent', async () => {
  const { sent } = show({ state: 'limited', text: '' })
  await userEvent.click(screen.getByRole('button', { name: 'Improve the text' }))
  await userEvent.type(
    screen.getByRole('textbox', { name: 'Say what to change' }),
    'With more energy{Enter}',
  )
  expect(await screen.findByRole('alert')).toHaveTextContent(/above the level/)
  await waitFor(() =>
    expect(sent).toEqual([{ action: 'custom', request: 'With more energy', text: 'thx' }]),
  )
  expect(screen.queryByRole('button', { name: 'Replace' })).toBeNull()
})

it('never replaces a text that changed after it was proposed', async () => {
  const { sent, replace, draft } = show({ state: 'ready', text: 'Thank you' })
  await userEvent.click(screen.getByRole('button', { name: 'Improve the text' }))
  await userEvent.click(screen.getByRole('button', { name: 'More formal' }))
  await screen.findByText('Thank you')
  draft.text = 'thx, see you on Monday'
  await userEvent.click(screen.getByRole('button', { name: 'Replace' }))
  expect(replace).not.toHaveBeenCalled()
  expect(screen.getByRole('alert')).toHaveTextContent(/changed in the meantime/)
  expect(screen.queryByRole('button', { name: 'Replace' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Replace' }))
  expect(sent.at(-1)).toEqual({ action: 'formal', text: 'thx, see you on Monday' })
  expect(replace).toHaveBeenCalledWith('Thank you')
})
