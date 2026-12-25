import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import ServerAppearancePage from './ServerAppearancePage'
import { showPage } from './testPage'

const now = { palette: 'pine', font_pair: 'syna', page_layout: 'stacked', capabilities: [] }

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => {
  vi.unstubAllGlobals()
  document.documentElement.removeAttribute('data-palette')
})

it('opens on the colours, paints the one chosen and takes it back', async () => {
  let saved: object = now
  const { sent } = showPage(ServerAppearancePage, {
    'GET instance': () => saved,
    'PATCH instance/settings': (body: unknown) => (saved = { ...saved, ...(body as object) }),
  })
  await userEvent.click(await screen.findByRole('radio', { name: 'Plum' }))
  await waitFor(() => expect(document.documentElement.dataset.palette).toBe('plum'))
  await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))
  await waitFor(() => expect(screen.getByRole('radio', { name: 'Pine' })).toBeChecked())
  expect(sent.map(({ body }) => body)).toEqual([{ palette: 'plum' }, { palette: 'pine' }])
})
