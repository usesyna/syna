import type { TFunction } from 'i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'

/** What went wrong with a bot or a webhook, said so that the person knows what to do. */
export function botError(error: unknown, t: TFunction<'bots'>): string {
  if (isApiError(error)) {
    switch (error.code) {
      case 'bot.name_taken':
        return t('errors.nameTaken')
      case 'bot.not_found':
        return t('errors.notFound')
      case 'bot.inactive':
        return t('errors.inactive')
      case 'bot.too_many_tokens':
        return t('errors.tooManyTokens')
      case 'bot.already_added':
        return t('errors.alreadyAdded')
      case 'conversation.archived':
        return t('errors.archived')
      case 'permission.guest_not_allowed':
        return t('errors.guest')
    }
    if (isApiError(error, 403) || isApiError(error, 404)) {
      // A private channel or a direct conversation only lets in people who are part of it.
      return t('errors.private')
    }
  }
  return errorMessage(error)
}
