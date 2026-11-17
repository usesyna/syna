import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { AccountSection } from '@/features/account/Section'
import { useToast } from '@/lib/toast'
import { callError, isCode, useClearMeetingLink, useMeetingLink, useSaveMeetingLink } from './api'

/** The person's own meeting room, in their account. */
export function MeetingLinkSection() {
  const { t } = useTranslation('calls')
  const link = useMeetingLink()
  return (
    <AccountSection title={t('link.sectionTitle')} lead={t('link.sectionLead')}>
      {link.isPending ? (
        <Skeleton className="h-9 max-w-96 rounded-sm" />
      ) : link.isError ? (
        <FormAlert>{callError(link.error, t)}</FormAlert>
      ) : (
        // A new key starts the form from the saved link after it changes elsewhere.
        <MeetingLinkForm key={link.data.url ?? ''} saved={link.data.url} host={link.data.host} />
      )}
    </AccountSection>
  )
}

function MeetingLinkForm({ saved, host }: { saved: string | null; host: string | null }) {
  const { t } = useTranslation('calls')
  const notify = useToast()
  const save = useSaveMeetingLink()
  const clear = useClearMeetingLink()
  const [url, setUrl] = useState(saved ?? '')
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = url.trim()

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!trimmed) return
    save.mutate({ url: trimmed }, { onSuccess: () => notify({ title: t('link.saved') }) })
  }

  const fieldError =
    showErrors && !trimmed
      ? t('link.required')
      : isCode(save.error, 'call.link_invalid')
        ? callError(save.error, t)
        : undefined

  return (
    <form onSubmit={submit} noValidate className="grid max-w-96 gap-4">
      {save.isError && !isCode(save.error, 'call.link_invalid') ? (
        <FormAlert>{callError(save.error, t)}</FormAlert>
      ) : null}
      <FormField label={t('link.label')} help={t('link.help')} error={fieldError}>
        <Input
          type="url"
          inputMode="url"
          value={url}
          placeholder={t('link.placeholder')}
          autoComplete="off"
          spellCheck={false}
          maxLength={1000}
          onChange={(event) => setUrl(event.target.value)}
        />
      </FormField>
      {host ? <p className="text-sm text-fg-muted">{t('link.current', { host })}</p> : null}
      <p className="text-xs text-fg-subtle">{t('link.privacy')}</p>
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          loading={save.isPending}
          disabled={trimmed === (saved ?? '')}
        >
          {t('link.save')}
        </Button>
        {saved ? (
          <Button
            type="button"
            variant="ghost"
            loading={clear.isPending}
            onClick={() =>
              clear.mutate(undefined, { onSuccess: () => notify({ title: t('link.removed') }) })
            }
          >
            {t('link.remove')}
          </Button>
        ) : null}
      </div>
    </form>
  )
}
