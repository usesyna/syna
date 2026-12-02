import { expect, it } from 'vitest'
import i18n from '@/i18n'
import { deliveryError } from './webhooks'

it('says the reasons the server records for a delivery in the reader language', () => {
  const t = i18n.getFixedT('it', 'automations')
  expect(deliveryError('The address could not be reached', t)).toBe(
    'Non è stato possibile raggiungere l’indirizzo.',
  )
  expect(deliveryError('The address answered with the status 503', t)).toBe(
    'L’indirizzo ha risposto con lo stato 503.',
  )
  expect(deliveryError('The address did not answer within 10 seconds', t)).toBe(
    'L’indirizzo non ha risposto entro 10 secondi.',
  )
  expect(deliveryError('Not sent: the rule was changed', t)).toBe(
    'Non inviato: la regola è stata modificata.',
  )
  // A reason this app does not know yet is shown as the server says it.
  expect(deliveryError('Something new', t)).toBe('Something new')
})
