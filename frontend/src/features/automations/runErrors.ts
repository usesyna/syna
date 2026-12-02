import type { TFunction } from 'i18next'

// What the server says, in English, when what a rule read may not go where it writes
// (`actions.SourcesChanged`), before and after its wording changed.
const SOURCES_CHANGED = [
  'What this rule read may not be shown where it writes: a source is above the level of the destination, or changed while the rule ran. Nothing was written.',
  'What this rule read changed while it ran, so nothing was written.',
]

/** Why a run or a test of a rule failed, in the reader's language when it is known. */
export function runError(text: string, t: TFunction<'automations'>): string {
  return SOURCES_CHANGED.includes(text.trim()) ? t('history.sourcesChanged') : text
}
