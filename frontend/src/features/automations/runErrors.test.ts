import { expect, it } from 'vitest'
import i18n from '@/i18n'
import { runError } from './runErrors'

it('says why nothing was written in the reader language, and other reasons as given', async () => {
  await i18n.changeLanguage('it')
  const t = i18n.getFixedT('it', 'automations')
  expect(runError('What this rule read changed while it ran, so nothing was written.', t)).toMatch(
    /^Quello che la regola ha letto/,
  )
  expect(runError('No model is configured for automations.', t)).toBe(
    'Nessun modello è configurato per le automazioni.',
  )
  expect(runError('The message could not be posted: Archived', t)).toBe(
    'Non è stato possibile pubblicare il messaggio: Archived',
  )
  expect(runError('The page is gone.', t)).toBe('The page is gone.')
  await i18n.changeLanguage('en')
})
