import i18n from '@/i18n'

/** What a recording made here is called, from its file; null for any other file. */
export function voiceName(file: string, type: string): string | null {
  if (!type.startsWith('audio/')) return null
  const [, hours, minutes] = /^voice-(\d\d)-(\d\d)-\d\d\.\w+$/.exec(file) ?? []
  if (!hours) return null
  const time = new Intl.DateTimeFormat(i18n.language, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(2026, 0, 1, Number(hours), Number(minutes)))
  // One o'clock takes another article in Italian.
  return i18n.t(Number(hours) === 1 ? 'voice.nameAtOne' : 'voice.nameAt', {
    ns: 'conversations',
    time,
  })
}
