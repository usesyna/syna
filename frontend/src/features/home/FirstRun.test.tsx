import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'
import type { Project, Workspace } from '@/api/hooks'
import i18n from '@/i18n'
import { FirstRun } from './FirstRun'

vi.mock('@/api/hooks', () => ({ useWorkspaces: () => [] }))
vi.mock('./api', () => ({
  useSampleStatus: () => ({ isPending: false, data: { offered: true, sample: null } }),
  useCreateSample: () => ({ mutate: vi.fn(), isPending: false }),
  useRemoveSample: () => ({ mutate: vi.fn(), isPending: false }),
}))

const workspace = { slug: 'studio', kind: 'company' } as Workspace
const general = { slug: 'general', name: 'General' } as Project

it.each([false, true])(
  'offers the source and the page only when no first steps follow (guided: %s)',
  async (sampleOnly) => {
    await i18n.changeLanguage('en')
    render(
      <MemoryRouter>
        <FirstRun workspace={workspace} project={general} canWrite sampleOnly={sampleOnly} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('heading', { name: 'Explore a sample company' })).toBeVisible()
    const repeated = ['Three ways to begin', 'Connect a first source', 'Write a first page']
    for (const name of repeated) {
      expect(screen.queryAllByRole('heading', { name })).toHaveLength(sampleOnly ? 0 : 1)
    }
    expect(screen.queryAllByRole('link', { name: 'Open General' })).toHaveLength(sampleOnly ? 0 : 1)
  },
)
