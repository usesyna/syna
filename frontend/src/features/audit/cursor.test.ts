import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { isStaleCursor } from './cursor'

describe('isStaleCursor', () => {
  it('knows the answer to a cursor from before an upgrade', () => {
    expect(isStaleCursor(new ApiError(422, { code: 'audit.invalid_cursor' }))).toBe(true)
  })

  it('leaves every other failure to the error state', () => {
    expect(isStaleCursor(new ApiError(422, { code: 'request.invalid' }))).toBe(false)
    expect(isStaleCursor(new ApiError(500, {}))).toBe(false)
    expect(isStaleCursor(new Error('offline'))).toBe(false)
  })
})
