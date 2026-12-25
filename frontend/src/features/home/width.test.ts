import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { useHomeWide } from './width'

beforeEach(() => localStorage.clear())

it('follows the workspace until the person chooses, and again once they choose the same', () => {
  const { result, rerender } = renderHook(({ byDefault }) => useHomeWide('u', 'w', byDefault), {
    initialProps: { byDefault: false },
  })
  expect(result.current[0]).toBe(false)
  rerender({ byDefault: true })
  expect(result.current[0]).toBe(true)
  act(() => result.current[1](false))
  expect(result.current[0]).toBe(false)
  act(() => result.current[1](true))
  rerender({ byDefault: false })
  expect(result.current[0]).toBe(false)
})

it('keeps the choice of each workspace apart', () => {
  const one = renderHook(() => useHomeWide('u', 'w1', false))
  const two = renderHook(() => useHomeWide('u', 'w2', false))
  act(() => one.result.current[1](true))
  expect(one.result.current[0]).toBe(true)
  expect(two.result.current[0]).toBe(false)
})
