import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { Workspace } from '@/api/hooks'
import { TooltipProvider } from '@/components/ui/Tooltip'
import i18n from '@/i18n'
import { HomeWorkspaceTag, homeWorkspaceOf } from './home'

const acme = { id: 'w-acme', slug: 'acme', name: 'Acme', icon: null } as Workspace
const partners = { id: 'w-partners', slug: 'partners', name: 'Partners', icon: '🤝' } as Workspace

describe('home workspace of a conversation', () => {
  afterEach(() => void i18n.changeLanguage('en'))

  it('is named only for a conversation of another workspace the person is in', () => {
    const workspaces = [acme, partners]
    expect(homeWorkspaceOf({ workspace_id: acme.id }, workspaces, acme.id)).toBeUndefined()
    expect(homeWorkspaceOf({ workspace_id: partners.id }, workspaces, acme.id)).toBe(partners)
    expect(homeWorkspaceOf({ workspace_id: 'w-gone' }, workspaces, acme.id)).toBeUndefined()
  })

  it('is marked quietly with its icon and named for assistive technology', async () => {
    await i18n.changeLanguage('it')
    render(
      <TooltipProvider>
        <HomeWorkspaceTag workspace={partners} />
      </TooltipProvider>,
    )
    expect(screen.getByText('In Partners')).toHaveClass('sr-only')
    expect(screen.getByText('🤝')).toHaveAttribute('aria-hidden', 'true')
  })
})
