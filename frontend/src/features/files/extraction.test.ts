import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { canRetry, describeExtraction, pollDelay, reasonText } from './extraction'
import type { MemoryFile } from './extraction'

const en = i18n.getFixedT('en', 'files')
const it_ = i18n.getFixedT('it', 'files')

function fileWith(extraction: Partial<MemoryFile['extraction']>): MemoryFile {
  return {
    extraction: {
      state: 'done',
      detail: null,
      requested_at: '2026-01-01T00:00:00Z',
      finished_at: null,
      page_count: null,
      scanned_pages: null,
      truncated: false,
      ...extraction,
    },
  } as MemoryFile
}

describe('pollDelay', () => {
  it('starts at a second, grows, and never passes eight', () => {
    expect(pollDelay(0)).toBe(1000)
    expect(pollDelay(1)).toBe(1500)
    expect(pollDelay(3)).toBeGreaterThan(pollDelay(2))
    expect(pollDelay(30)).toBe(8000)
  })
})

describe('reasonText', () => {
  it('says the known reasons in the person language', () => {
    expect(reasonText('Text is extracted from files up to 25 MB', en)).toBe(
      'Text is read from files up to 25 MB.',
    )
    expect(reasonText('Text is extracted from files up to 25 MB', it_)).toBe(
      'Il testo si legge dai file fino a 25 MB.',
    )
    expect(reasonText('The PDF has 800 pages; the limit is 500', en)).toBe(
      'The PDF has 800 pages, over the limit of 500.',
    )
  })

  it('says that the text read before was kept', () => {
    const detail = 'The PDF has 800 pages; the limit is 500. The text read before was kept'
    expect(reasonText(detail, en)).toBe(
      'The PDF has 800 pages, over the limit of 500. The text read before is still here.',
    )
    expect(reasonText(detail, it_)).toContain('Il testo letto prima è rimasto.')
  })

  it('shows an unknown reason as it came, and nothing for no reason', () => {
    expect(reasonText('Something new', en)).toBe('Something new')
    expect(reasonText(null, en)).toBeNull()
  })
})

describe('describeExtraction', () => {
  it('is quiet when the text is ready, and says so when it was cut', () => {
    expect(describeExtraction(fileWith({}), en)).toMatchObject({ tone: 'success', help: null })
    expect(describeExtraction(fileWith({ truncated: true }), en).help).toMatch(/only the beginning/)
  })

  it('says what was read from a scan, what is missing and when there is nothing to read', () => {
    const read = describeExtraction(fileWith({ scanned_pages: 2 }), en)
    expect(read).toMatchObject({ label: 'Read from a scan', tone: 'success' })
    expect(read.help).toMatch(/check amounts and dates/)
    const partly = fileWith({ detail: '1 of 3 scanned pages could not be read', scanned_pages: 2 })
    expect(describeExtraction(partly, en).tone).toBe('warning')
    expect(describeExtraction(partly, it_).help).toMatch(/1 pagina scansionata su 3/)
    const off = 'Scans and photos are not read here: Tesseract is not installed on this server'
    const note = describeExtraction(fileWith({ state: 'no_text', detail: off }), en)
    expect(note.help).toMatch(/does not read scans yet/)
  })

  it('offers a retry only where trying again can help', () => {
    const can = (extraction: Partial<MemoryFile['extraction']>) =>
      canRetry(fileWith(extraction).extraction)
    expect(can({ state: 'failed' })).toBe(true)
    expect(can({ state: 'too_large' })).toBe(true)
    expect(can({ state: 'no_text' })).toBe(false)
    expect(can({ state: 'no_text', detail: 'Scans and photos are not read here: x' })).toBe(true)
    expect(can({})).toBe(false)
    expect(can({ detail: '1 of 3 scanned pages could not be read' })).toBe(true)
    expect(can({ state: 'queued' })).toBe(false)
    expect(can({ state: 'scanning' })).toBe(false)
  })
})
