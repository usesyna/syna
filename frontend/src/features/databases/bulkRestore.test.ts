import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import i18n from '@/i18n'
import { PartlyRestored, restoreFailure } from './bulkRestore'

describe('rows that cannot be restored together', () => {
  it('say that none was restored when one is gone, in both languages', () => {
    const gone = new ApiError(404, { code: 'database_row.not_found' })
    expect(restoreFailure(gone, i18n.getFixedT('en', 'databases'))).toMatch(/No row was restored/)
    expect(restoreFailure(gone, i18n.getFixedT('it', 'databases'))).toMatch(/Nessuna riga/)
  })

  it('send the person to restore the database first', () => {
    const trashed = new ApiError(409, { detail: 'The database is in the trash' })
    expect(restoreFailure(trashed, i18n.getFixedT('en', 'databases'))).toMatch(
      /Restore the database/,
    )
  })

  it('count what an earlier database already took back', () => {
    const error = new PartlyRestored(new ApiError(404), 3)
    expect(restoreFailure(error, i18n.getFixedT('en', 'databases'))).toMatch(
      /^3 rows were restored before this\. No row was restored/,
    )
  })
})
