import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { House } from 'lucide-react'
import type { ComponentProps } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { Sidebar } from './Sidebar'

function renderSidebar(extra: Partial<ComponentProps<typeof Sidebar>> = {}) {
  const router = createMemoryRouter([
    {
      path: '/',
      element: (
        <ThemeProvider>
          <TooltipProvider>
            <Sidebar
              workspace={{ id: 'acme', name: 'Acme Corp' }}
              nav={[{ id: 'home', label: 'Home', icon: <House aria-hidden />, href: '/' }]}
              projects={[
                {
                  id: 'atlas',
                  name: 'Atlas Platform',
                  items: [
                    {
                      id: 'auth',
                      title: 'Authentication redesign',
                      kind: 'page',
                      href: '/',
                      current: true,
                    },
                    { id: 'roadmap', title: 'Roadmap', kind: 'database', href: '/' },
                  ],
                },
              ]}
              sources={[
                {
                  id: 'gh',
                  name: 'GitHub',
                  kind: 'github',
                  href: '/',
                  sync: { state: 'synced', minutesAgo: 2 },
                },
              ]}
              user={{ name: 'Gabriele', role: 'Admin' }}
              {...extra}
            />
          </TooltipProvider>
        </ThemeProvider>
      ),
    },
  ])
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Sidebar', () => {
  beforeEach(async () => {
    localStorage.clear()
    document.documentElement.removeAttribute('data-theme')
    await i18n.changeLanguage('en')
  })

  it('switches between light and dark from the preferences of the user menu', async () => {
    const user = userEvent.setup()
    renderSidebar()
    expect(document.documentElement.dataset.theme).toBe('light')

    await user.click(screen.getByRole('button', { name: /^Account menu: Gabriele/ }))
    await user.click(screen.getByRole('menuitem', { name: 'Preferences' }))
    // A submenu item, chosen without moving the pointer out of the submenu's path.
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Dark' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('syna.theme')).toBe('dark')
  })

  it('changes language from the preferences of the user menu', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await user.click(screen.getByRole('button', { name: /^Account menu: Gabriele/ }))
    await user.click(screen.getByRole('menuitem', { name: 'Preferences' }))
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Italiano' }))
    expect(i18n.resolvedLanguage).toBe('it')
    expect(await screen.findByRole('heading', { name: 'Progetti' })).toBeInTheDocument()
  })

  it('marks the current page and collapses a project', async () => {
    const user = userEvent.setup()
    renderSidebar()
    expect(screen.getByRole('link', { name: 'Authentication redesign' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    const project = screen.getByRole('button', { name: 'Atlas Platform' })
    expect(project).toHaveAttribute('aria-expanded', 'true')
    await user.click(project)
    expect(project).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('link', { name: 'Roadmap' })).not.toBeInTheDocument()
  })

  it('shows only the conversations to a guest, with nothing to arrange', () => {
    renderSidebar({
      conversationsOnly: true,
      conversations: <h2>Conversations</h2>,
      more: <p>More</p>,
    })
    expect(screen.getByRole('heading', { name: 'Conversations' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Projects' })).not.toBeInTheDocument()
    expect(screen.queryByText('More')).not.toBeInTheDocument()
  })

  it('separates the groups of tools with a quiet line in the default order', () => {
    renderSidebar({
      nav: [
        { id: 'home', label: 'Home', icon: <House aria-hidden />, href: '/', group: 'daily' },
        { id: 'search', label: 'Search', icon: <House aria-hidden />, href: '/s', group: 'daily' },
        {
          id: 'memories',
          label: 'Memories',
          icon: <House aria-hidden />,
          href: '/m',
          group: 'knowledge',
        },
      ],
    })
    const nav = screen.getByRole('navigation', { name: 'Main' })
    expect(nav.querySelectorAll('[aria-hidden].h-px')).toHaveLength(1)
  })
})
