import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { TryStep } from './TryStep'

afterEach(() => vi.unstubAllGlobals())

it('shows the selected client’s verification steps when a proxy blocks the browser check', async () => {
  await i18n.changeLanguage('en')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 502 })))
  const queryClient = new QueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <TryStep
        client="cursor"
        url="https://syna.example/mcp"
        secret="test-token"
        tokenId={null}
        startCalls={0}
      />
    </QueryClientProvider>,
  )

  fireEvent.click(screen.getByRole('button', { name: 'Check the connection' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The browser couldn’t reach the server for assistants.',
  )
  expect(screen.getByText(/Open Cursor's settings/)).toBeVisible()
  expect(screen.getByText(/look for the token’s last use in Tokens and agents/)).toBeVisible()
})
