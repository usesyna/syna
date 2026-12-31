import { beforeAll, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import i18n from '@/i18n'
import { atlassianErrorMessage, kindName, stopReason } from './words'

const t = i18n.getFixedT('en', 'atlassianImport')

beforeAll(() => i18n.changeLanguage('en'))

it('says why an import stopped, also when the reason is new', () => {
  expect(stopReason('files_gone', t)).toMatch(/folder of the attachments/)
  expect(stopReason('something_new', t)).toBe(t('reasons.unexpected'))
  expect(stopReason(null, t)).toBe(t('reasons.unexpected'))
})

it('does not say to resume what cannot be resumed', () => {
  expect(stopReason('unexpected', t, true)).toMatch(/resume/)
  expect(stopReason('unexpected', t, false)).not.toMatch(/resume/)
  expect(stopReason('something_new', t, false)).toBe(t('reasons.unexpected_unread'))
})

// What the readers of the backend refuse a backup for: resuming does not help with any of it,
// but for the room on the disk.
it.each([
  'not_a_backup',
  'not_jira',
  'not_confluence',
  'csv_backup',
  'no_room',
  'xml_broken',
  'xml_entities',
  'xml_too_complex',
  'archive_gone',
  'archive_incomplete',
  'archive_not_zip',
  'archive_too_many_files',
  'archive_index_too_large',
  'archive_too_large',
  'archive_suspicious',
])('says what is wrong with a backup in words of its own: %s', (code) => {
  for (const language of ['en', 'it']) {
    const words = i18n.getFixedT(language, 'atlassianImport')
    const said = stopReason(code, words)
    expect(said).not.toBe(words('reasons.unexpected'))
    // The job leaves the code alone, without its numbers; and nothing came from Notion.
    expect(said).not.toMatch(/\{\{|Notion/)
  }
})

it('puts a refusal of the server in words', () => {
  const refused = new ApiError(409, { code: 'atlassian_import.nothing_chosen' })
  expect(atlassianErrorMessage(refused)).toBe('Choose what to import first.')
})

it('names a kind this app does not know yet', () => {
  expect(kindName('issue_comment', t)).toBe('Issue comments')
  expect(kindName('service_desk', t)).toBe('service desk')
})
