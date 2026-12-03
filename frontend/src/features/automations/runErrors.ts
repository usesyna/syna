import type { TFunction } from 'i18next'

/** Why a run or a test failed, as the server writes it in English, by its key here. */
const RUN_ERRORS: Record<string, string> = {
  // `actions.SourcesChanged`, before and after its wording changed.
  'What this rule read may not be shown where it writes: a source is above the level of the destination, or changed while the rule ran. Nothing was written.':
    'sourcesChanged',
  'What this rule read changed while it ran, so nothing was written.': 'sourcesChanged',
  'The model provider failed. Details are in the server log.': 'providerFailed',
  'The content is above what may be sent to the model provider.': 'aboveProvider',
  'No model is configured for automations.': 'noModel',
  'The rule failed unexpectedly; the details are in the server log.': 'unexpected',
  'The run stopped before it finished (its worker ended): it is run again.': 'abandoned',
  'The connection this rule calls no longer exists': 'connectionGone',
  'An earlier attempt sent this action and stopped before the source answered: it may have been delivered, so it is not sent again. Check the source.':
    'maybeDelivered',
  'The connection refused the action: The source did not answer in time. Check in the source whether the change was made before trying again.':
    'sourceTimeout',
  'The connection refused the action. Details are in the server log.': 'connectionRefused',
  'The connection action could not run. Details are in the server log.': 'actionNotRun',
  'A row action could not be applied.': 'rowAction',
  'A database, property or action used by the rule is unavailable.': 'unavailable',
  'The webhook this rule sends to no longer exists': 'webhookGone',
}
// A failure followed by what refused it, which stays as given.
const NOT_POSTED = 'The message could not be posted: '

/** Why a run or a test of a rule failed, in the reader's language when it is known. */
export function runError(text: string, t: TFunction<'automations'>): string {
  const key = RUN_ERRORS[text.trim()]
  if (key) return t(`history.errors.${key}` as 'history.errors.unexpected')
  if (text.startsWith(NOT_POSTED)) {
    return t('history.errors.notPosted', { detail: text.slice(NOT_POSTED.length) })
  }
  return text
}
