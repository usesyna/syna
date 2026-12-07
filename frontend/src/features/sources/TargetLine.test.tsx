import { render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import { TargetLine } from './parts'

afterEach(async () => {
  await i18n.changeLanguage('en')
})

const target = { project_id: null, level_rank: 10, private: false }

it('says a source of the whole instance files by its rules, not into an unknown project', async () => {
  const view = render(
    <TargetLine connection={{ ...target, scope: 'instance' }} projects={[]} levels={[]} />,
  )
  expect(screen.getByText('Filed by its rules')).toBeVisible()
  expect(screen.queryByText('Unknown project')).toBeNull()
  view.unmount()
  await i18n.changeLanguage('it')
  render(<TargetLine connection={{ ...target, scope: 'instance' }} projects={[]} levels={[]} />)
  expect(screen.getByText('Smistata dalle sue regole')).toBeVisible()
})

it('still says when the project of a workspace source is unknown', () => {
  render(<TargetLine connection={{ ...target, scope: 'shared' }} projects={[]} levels={[]} />)
  expect(screen.getByText('Unknown project')).toBeVisible()
})
