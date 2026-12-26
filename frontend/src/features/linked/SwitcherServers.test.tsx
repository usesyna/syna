import { act, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { queryKeys } from '@/api/hooks'
import i18n from '@/i18n'
import { linkedKeys } from './api'
import { showLinked } from './testLinked'

beforeEach(() => i18n.changeLanguage('en'))
afterEach(() => vi.unstubAllGlobals())

it('has no servers left once linking is off here', async () => {
  const { client } = showLinked('search', {})
  await screen.findByRole('searchbox')
  await act(async () => {
    client.setQueryData(queryKeys.instance, { capabilities: [] } as never)
  })
  expect(await screen.findByText('This server is not among yours')).toBeInTheDocument()
  // Turning it on again asks anew: the links there were have ended.
  expect(client.getQueryData(linkedKeys.servers)).toBeUndefined()
  expect(client.getQueryCache().findAll({ queryKey: ['linked'] })).toEqual([])
})
