import { describe, expect, it } from 'vitest'
import { countParts, downloadUrl, isRunning, stageOf } from './api'

describe('isRunning', () => {
  it('is true while the export is waiting or being built', () => {
    expect(isRunning('queued')).toBe(true)
    expect(isRunning('running')).toBe(true)
    for (const status of ['ready', 'failed', 'expired'] as const)
      expect(isRunning(status)).toBe(false)
  })
})

describe('downloadUrl', () => {
  it('puts the path under the API root, and is empty when nothing can be downloaded', () => {
    expect(downloadUrl({ download_path: '/exports/abc/download' })).toBe(
      '/api/v1/exports/abc/download',
    )
    expect(downloadUrl({ download_path: null })).toBeNull()
  })
})

describe('stageOf', () => {
  it('knows the four stages and ignores anything else', () => {
    expect(stageOf({ stage: 'packing' })).toBe('packing')
    expect(stageOf({ stage: 'unheard' })).toBeNull()
    expect(stageOf({ stage: null })).toBeNull()
  })
})

describe('countParts', () => {
  it('keeps the non-empty counts in a fixed order', () => {
    expect(countParts({ facts: 3, pages: 10, attachments: 0 })).toEqual([
      ['pages', 10],
      ['facts', 3],
    ])
  })
})
