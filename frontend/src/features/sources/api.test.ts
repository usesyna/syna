import { QueryClient } from '@tanstack/react-query'
import { expect, it } from 'vitest'
import { forgetConnection, sourceKeys, storeConnection } from './api'
import type { Connection } from './api'

const source = (id: string, name = `Source ${id}`) =>
  ({ id, name, scope: 'instance', workspace_id: 'n' }) as Connection

it('keeps the list of the whole instance up to date as its sources change', () => {
  const client = new QueryClient()
  client.setQueryData(sourceKeys.instance, [source('a')])
  const stale = () => client.getQueryState(sourceKeys.instance)?.isInvalidated

  storeConnection(client, source('a', 'Renamed'))
  expect(client.getQueryData(sourceKeys.instance)).toEqual([source('a', 'Renamed')])
  expect(stale()).toBe(true)

  client.setQueryData(sourceKeys.instance, [source('a')])
  storeConnection(client, source('b'))
  expect(client.getQueryData(sourceKeys.instance)).toEqual([source('a'), source('b')])

  client.setQueryData(sourceKeys.instance, [source('a'), source('b')])
  forgetConnection(client, source('a'))
  expect(client.getQueryData(sourceKeys.instance)).toEqual([source('b')])
  expect(stale()).toBe(true)
})

it('leaves the list of the whole instance alone for a workspace source', () => {
  const client = new QueryClient()
  client.setQueryData(sourceKeys.instance, [source('a')])
  storeConnection(client, { ...source('c'), scope: 'shared' } as Connection)
  expect(client.getQueryData(sourceKeys.instance)).toEqual([source('a')])
  expect(client.getQueryState(sourceKeys.instance)?.isInvalidated).toBe(false)
})
