import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { ProjectBoards } from './ProjectBoards'

vi.mock('@/api/hooks', () => ({
  useLevels: () => ({ data: [{ rank: 10, name: 'Internal', color: '#2563eb' }] }),
}))
vi.mock('./useWhiteboardActions', () => ({
  useWhiteboardActions: () => ({ creating: false, createWhiteboard: vi.fn() }),
}))
vi.mock('./api', () => ({
  useWhiteboards: () => ({
    data: [
      {
        id: 'flow',
        version: 1,
        has_preview: false,
        title: 'Flow',
        level_rank: 10,
        updated_at: new Date(Date.now() - 3 * 86_400_000).toISOString(),
      },
      {
        id: 'empty',
        version: 0,
        has_preview: false,
        title: '',
        level_rank: 10,
        updated_at: new Date().toISOString(),
      },
    ],
  }),
  usePreviewUrl: () => '/api/v1/whiteboards/flow/preview?v=1',
}))

afterEach(async () => {
  cleanup()
  await i18n.changeLanguage('en')
})

it.each([
  ['en', 'Whiteboards', 'Outline of Flow', '3 days ago', 'Internal', 'Nothing drawn yet'],
  ['it', 'Lavagne', 'Schema di Flow', '3 giorni fa', 'Interno', 'Ancora niente di disegnato'],
])(
  'shows a localized board outline and blank card in %s',
  async (language, heading, outline, relativeTime, level, blank) => {
    await i18n.changeLanguage(language)
    render(
      <MemoryRouter>
        <ProjectBoards
          workspace={{ id: 'work', slug: 'work', kind: 'company' } as Workspace}
          project={{ id: 'project', slug: 'project', role: 'viewer' } as Project}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('heading', { name: heading })).toBeInTheDocument()
    const image = screen.getByRole('img', { name: outline })
    expect(image).toHaveAttribute('src', '/api/v1/whiteboards/flow/preview?v=1&outline=true')
    fireEvent.load(image)
    expect(image).toHaveClass('opacity-40')
    expect(screen.getByText(relativeTime)).toBeInTheDocument()
    expect(screen.getAllByText(level)).toHaveLength(2)
    expect(screen.getByText(blank)).toBeInTheDocument()
  },
)
