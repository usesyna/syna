import type { TFunction } from 'i18next'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { isApiError } from '@/api/client'
import { useAudiencePreview } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { parseEmails, useInviteGuests } from './api'
import type { GuestInvites } from './api'

function inviteProblem(error: unknown, t: TFunction<'guests'>): string {
  if (isApiError(error)) {
    if (error.code === 'guest.not_allowed') return t('invite.switchedOff')
    if (error.code === 'guest.clearance_below_channel') return t('invite.clearance')
    if (error.code === 'guest.not_allowed_for_you' || error.status === 403) {
      return t('invite.notAllowed')
    }
  }
  return errorMessage(error)
}

/** Invites guests to one channel, saying what they will reach before and what to send after. */
export function InviteGuests({
  conversation,
  onClose,
}: {
  conversation: Conversation
  onClose: () => void
}) {
  const { t } = useTranslation('guests')
  const invite = useInviteGuests(conversation.workspace_id, conversation.id)
  // The audience of the channel as it counts today, guests included.
  const audience = useAudiencePreview(conversation.id, {})
  const [text, setText] = useState('')
  const [empty, setEmpty] = useState(false)
  const [result, setResult] = useState<GuestInvites | null>(null)
  const emails = parseEmails(text)

  function submit(event: FormEvent) {
    event.preventDefault()
    setEmpty(emails.length === 0)
    if (!emails.length) return
    invite.mutate(emails, { onSuccess: setResult })
  }

  if (result) {
    return (
      <div className="grid gap-4" role="status">
        <h3 className="text-sm font-semibold">{t('invite.created')}</h3>
        <p className="text-sm text-fg-muted">{t('invite.createdBody')}</p>
        {result.invites.map((item) => (
          <CopyField
            key={item.id}
            label={t('invite.for', { email: item.email })}
            value={item.link}
          />
        ))}
        {result.skipped.length ? (
          <ul className="text-sm text-warning-text">
            {result.skipped.map((item) => (
              <li key={item.email}>
                {item.email}: {t('invite.alreadyMember')}
              </li>
            ))}
          </ul>
        ) : null}
        <div>
          <Button variant="primary" size="sm" onClick={onClose}>
            {t('invite.done')}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <h3 className="text-sm font-semibold">{t('invite.title')}</h3>
      <p className="text-sm text-fg-muted">{t('invite.lead')}</p>
      {audience.data ? (
        <p className="rounded-md bg-subtle px-3 py-2 text-sm text-fg-muted">
          {t('invite.reach', {
            name: conversation.name ?? '',
            count: audience.data.current_readers,
          })}
        </p>
      ) : null}
      {invite.isError ? <FormAlert>{inviteProblem(invite.error, t)}</FormAlert> : null}
      <FormField
        label={t('invite.emails')}
        help={t('invite.emailsHelp')}
        error={empty ? t('invite.none') : null}
      >
        <Textarea
          rows={3}
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="ana@partner.com"
          spellCheck={false}
        />
      </FormField>
      <div className="flex gap-2">
        <Button type="submit" variant="primary" loading={invite.isPending}>
          {t('invite.submit')}
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          {t('invite.cancel')}
        </Button>
      </div>
    </form>
  )
}
