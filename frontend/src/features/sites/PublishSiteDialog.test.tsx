import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { PublishSiteDialog } from './PublishSiteDialog'

it('lists only included content and requires explicit audience confirmation', async () => {
  await i18n.changeLanguage('en')
  const onConfirm = vi.fn()
  const onClose = vi.fn()
  const user = userEvent.setup()
  render(
    <PublishSiteDialog
      preview={{
        url: 'https://syna.example/s/field-guide',
        preview: 'preview',
        attachments: 1,
        databases: [],
        nodes: [
          {
            id: 'a',
            parent_id: null,
            title: 'Field guide',
            icon: null,
            kind: 'doc',
            included: true,
            confirmed: true,
          },
          {
            id: 'b',
            parent_id: 'a',
            title: 'Private draft',
            icon: null,
            kind: 'doc',
            included: false,
            confirmed: false,
          },
          {
            id: 'c',
            parent_id: 'a',
            title: 'Packing list',
            icon: null,
            kind: 'database',
            included: true,
            confirmed: false,
          },
        ],
      }}
      live={false}
      pending={false}
      error={null}
      onConfirm={onConfirm}
      onClose={onClose}
    />,
  )
  const dialog = within(screen.getByRole('dialog', { name: 'Who can read this site?' }))
  expect(dialog.getByText('Field guide')).toBeVisible()
  expect(dialog.getByText('Packing list')).toBeVisible()
  expect(dialog.getByText('1 downloadable file')).toBeVisible()
  expect(dialog.queryByText('Private draft')).toBeNull()
  const publish = dialog.getByRole('button', { name: 'Publish site' })
  expect(publish).toBeDisabled()
  await user.click(dialog.getByRole('checkbox'))
  await user.click(publish)
  expect(onConfirm).toHaveBeenCalledOnce()
})
