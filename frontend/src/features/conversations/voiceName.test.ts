import { afterEach, expect, it } from 'vitest'
import i18n from '@/i18n'
import { voiceName } from './voiceName'

afterEach(() => i18n.changeLanguage('en'))

it('calls a recording by its time, in the language of the reader', async () => {
  expect(voiceName('voice-09-05-12.webm', 'audio/webm')).toMatch(/^Voice note, 9:05.AM$/)
  await i18n.changeLanguage('it')
  expect(voiceName('voice-09-05-12.webm', 'audio/webm')).toBe('Vocale delle 9:05')
  expect(voiceName('voice-13-40-00.m4a', 'audio/webm')).toBe('Vocale delle 13:40')
  expect(voiceName('voice-01-05-12.m4a', 'audio/webm')).toBe("Vocale dell'1:05")
  expect(voiceName('voices.mp3', 'audio/mpeg')).toBeNull()
  expect(voiceName('voice-09-05-12.pdf', 'application/pdf')).toBeNull()
})
