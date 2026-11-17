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

  it('explains a scan and what to do about it', () => {
    const note = describeExtraction(
      fileWith({ state: 'no_text', detail: 'No text found: the PDF may be a scan' }),
      en,
    )
    expect(note.label).toBe('No text found')
    expect(note.help).toMatch(/may be a scan/)
    expect(note.help).toMatch(/text recognition/)
  })

  it('offers a retry only where trying again can help', () => {
    expect(canRetry('failed')).toBe(true)
    expect(canRetry('too_large')).toBe(true)
    expect(canRetry('no_text')).toBe(false)
    expect(canRetry('done')).toBe(false)
    expect(canRetry('queued')).toBe(false)
  })
})
