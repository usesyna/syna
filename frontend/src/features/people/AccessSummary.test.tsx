import { render, screen } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import type { Level } from '@/api/hooks'
import i18n from '@/i18n'
import { AccessSummary } from './AccessSummary'

const levels = [
  { id: '1', name: 'Open', rank: 0 },
  { id: '2', name: 'Secret', rank: 20 },
] as Level[]

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

it('says what an invited person reads, and what stays hidden', () => {
  render(
    <AccessSummary
      role="editor"
      clearanceRank={10}
      levels={levels}
      projects={[
        { name: 'Web', role: 'editor' },
        { name: 'Studio', role: 'editor' },
        { name: 'Price list', role: 'viewer' },
        { name: 'Events', role: 'admin' },
        { name: 'Board', role: null },
      ]}
    />,
  )
  const summary = screen.getByRole('status', { name: 'What they get' })
  expect(summary).toHaveTextContent('They can read and write in 2 projects: Web and Studio.')
  // A role given in a project counts there, not the one of the workspace.
  expect(summary).toHaveTextContent('They can manage 1 project: Events.')
  expect(summary).toHaveTextContent('They can read 1 project: Price list.')
  expect(summary).toHaveTextContent('They will not see: Board. Content marked Secret stays hidden.')
})

it('names a few projects of many, and hides nothing from an owner', () => {
  const many = ['A', 'B', 'C', 'D', 'E', 'F', 'G']
  render(
    <AccessSummary
      role="owner"
      clearanceRank={0}
      levels={levels}
      projects={many.map((name) => ({ name, role: 'owner' }))}
    />,
  )
  const summary = screen.getByRole('status')
  expect(summary).toHaveTextContent('all its 7 projects: A, B, C, D, and 3 others.')
  expect(summary).not.toHaveTextContent('hidden')
})
