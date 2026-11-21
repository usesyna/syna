import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import i18n from '@/i18n'
import type { Property } from '../model/types'
import { ConvertDialog } from './ConvertDialog'

const convertProperty = vi.fn()
vi.mock('../context', () => ({
  useDatabaseContext: () => ({ actions: { convertProperty }, database: { id: 'db' } }),
}))

it('refreshes a stale preview and asks the user to confirm the updated losses', async () => {
  await i18n.changeLanguage('en')
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onClose = vi.fn()
  const prop: Property = {
    id: 'estimate',
    name: 'Estimate',
    type: 'text',
    config: {},
    deleted_at: null,
  }
  convertProperty
    .mockResolvedValueOnce({
      preview_token: 'first',
      converted: 1,
      lost: 1,
      templates_lost: 0,
      affected_rollups: [],
    })
    .mockRejectedValueOnce(
      new ApiError(409, { code: 'database_property.conversion_preview_required' }),
    )
    .mockResolvedValueOnce({
      preview_token: 'second',
      converted: 2,
      lost: 0,
      templates_lost: 1,
      affected_rollups: [],
    })
    .mockResolvedValueOnce({ applied: true })
  render(
    <QueryClientProvider client={client}>
      <ConvertDialog prop={prop} type="number" onClose={onClose} />
    </QueryClientProvider>,
  )

  await user.click(
    await screen.findByRole('checkbox', { name: 'I understand that 1 value will be lost' }),
  )
  const apply = screen.getByRole('button', { name: 'Change type' })
  await user.click(apply)
  expect(convertProperty).toHaveBeenNthCalledWith(
    2,
    prop,
    'number',
    {},
    false,
    undefined,
    'first',
    true,
  )

  expect(
    await screen.findByText('1 template will lose its default value for this property.'),
  ).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('Review the updated preview')
  const confirm = screen.getByRole('checkbox', {
    name: 'I understand that the values listed above will be lost',
  })
  expect(confirm).not.toBeChecked()
  expect(apply).toBeDisabled()
  expect(onClose).not.toHaveBeenCalled()

  await user.click(confirm)
  await user.click(apply)
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce())
  expect(convertProperty).toHaveBeenLastCalledWith(
    prop,
    'number',
    {},
    false,
    undefined,
    'second',
    true,
  )
})
