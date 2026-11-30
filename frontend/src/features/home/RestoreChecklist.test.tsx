import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import { dismiss, isDismissed } from './dismissal'
import { RestoreChecklist } from './RestoreChecklist'

afterEach(() => localStorage.clear())

it('lists hidden first steps and brings one back', async () => {
  await i18n.changeLanguage('en')
  dismiss('ada', 'studio')
  const client = new QueryClient()
  client.setQueryData(['me'], {
    user: { id: 'ada' },
    workspaces: [
      { id: 'studio', slug: 'studio', name: 'Studio', kind: 'company', role: 'owner' },
      { id: 'home', slug: 'home', name: 'Home', kind: 'personal', role: 'owner' },
    ],
  })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <RestoreChecklist />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  expect(screen.getByText('Studio')).toBeVisible()
  expect(screen.queryByText('Home')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Show again' }))
  expect(isDismissed('ada', 'studio')).toBe(false)
  expect(screen.getByText('No first steps are hidden.')).toBeVisible()
  client.clear()
})
