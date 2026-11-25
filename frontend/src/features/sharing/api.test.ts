import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { previewScope, scopeMissing, stalePreview } from './api'
import type { PublicLinkPreview } from './api'

const preview = {
  title: 'Plan',
  include_subpages: true,
  page_ids: ['a', 'b'],
  attachment_ids: ['f'],
  level_rank: 20,
  project_id: 'p1',
  databases: 0,
} as PublicLinkPreview

describe('public link confirmation', () => {
  it('sends back the scope of the preview exactly', () => {
    expect(previewScope(preview)).toEqual({
      page_ids: ['a', 'b'],
      attachment_ids: ['f'],
      level_rank: 20,
      project_id: 'p1',
      database_values: false,
    })
  })

  it('acknowledges database values only when the preview showed them', () => {
    expect(previewScope({ ...preview, databases: 2 }).database_values).toBe(true)
  })

  it('reads the fresh preview of a stale answer', () => {
    const stale = new ApiError(409, { code: 'public_link.preview_stale', params: { preview } })
    expect(stalePreview(stale)).toBe(preview)
    expect(stalePreview(new ApiError(409, { code: 'other' }))).toBeNull()
    expect(stalePreview(new ApiError(409, { code: 'public_link.preview_stale' }))).toBeNull()
  })

  it('recognises a confirmation without scope', () => {
    expect(scopeMissing(new ApiError(422, { code: 'public_link.scope_required' }))).toBe(true)
    expect(scopeMissing(new ApiError(422, { code: 'request.invalid' }))).toBe(false)
  })
})
