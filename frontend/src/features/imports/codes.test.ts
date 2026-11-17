import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import i18n from '@/i18n'
import { IMPORT_CODES, importErrorMessage } from './codes'

const message = (lng: 'en' | 'it', error: unknown) =>
  importErrorMessage(error, i18n.getFixedT(lng, 'imports') as never)

describe('the codes of the imports', () => {
  it('each say something in English and in Italian', () => {
    for (const code of IMPORT_CODES) {
      const error = new ApiError(409, {
        code,
        detail: 'Server words',
        params: { days: 30, max_files: 5000, limit_mb: 500 },
      })
      const en = message('en', error)
      const it = message('it', error)
      expect(en, code).not.toBe('Server words')
      expect(it, code).not.toBe('Server words')
      expect(it, code).not.toBe(en)
    }
  })

  it('state the values the server gives', () => {
    expect(
      message('en', new ApiError(409, { code: 'import.cannot_undo', params: { days: 7 } })),
    ).toBe('Only an import that finished in the last 7 days can be undone.')
    expect(
      message(
        'it',
        new ApiError(422, { code: 'import.archive_too_many_files', params: { max_files: 5000 } }),
      ),
    ).toContain('5000')
    expect(
      message(
        'en',
        new ApiError(413, { code: 'import.archive_too_large', params: { limit_mb: 500 } }),
      ),
    ).toContain('500 MB')
  })

  it('fall back to the generic sentence for a code it does not know', () => {
    const error = new ApiError(409, { code: 'import.something_new', detail: 'Something new' })
    expect(message('en', error)).toContain('Something new')
  })
})
