import { act, render, screen } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { expect, it, vi } from 'vitest'
import { RootRedirect } from './guards'

vi.mock('@/api/hooks', () => ({
  useInstance: () => ({ data: { setup_required: false } }),
  useMe: () => ({ data: { workspaces: [{ id: '1', slug: 'acme' }] } }),
}))

it('leads home also when a link to the same place arrives before the page is there', async () => {
  const pages: (() => void)[] = []
  const router = createMemoryRouter([
    { path: '/', element: <RootRedirect /> },
    {
      path: '*',
      lazy: () =>
        new Promise((resolve) => pages.push(() => resolve({ element: <p>The workspace</p> }))),
    },
  ])
  render(<RouterProvider router={router} />)
  await act(async () => {})
  await act(() => router.navigate('/'))
  await act(async () => pages.forEach((load) => load()))
  expect(await screen.findByText('The workspace')).toBeTruthy()
})
