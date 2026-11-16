import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { House } from 'lucide-react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { ThemeProvider } from '@/lib/theme'
import { Sidebar } from './Sidebar'

function renderSidebar() {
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
            />
          </TooltipProvider>
        </ThemeProvider>
      ),
    },
  ])
  return render(<RouterProvider router={router} />)
}

describe('Sidebar', () => {
  beforeEach(async () => {
    localStorage.clear()
    document.documentElement.removeAttribute('data-theme')
    await i18n.changeLanguage('en')
  })

  it('switches between light and dark from the user footer', async () => {
    const user = userEvent.setup()
    renderSidebar()
    expect(document.documentElement.dataset.theme).toBe('light')

    await user.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('syna.theme')).toBe('dark')

    await user.click(screen.getByRole('button', { name: 'Switch to light theme' }))
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('changes language from the preferences menu', async () => {
    const user = userEvent.setup()
    renderSidebar()
    await user.click(screen.getByRole('button', { name: 'Preferences' }))
    await user.click(screen.getByRole('menuitemradio', { name: 'Italiano' }))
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
})
