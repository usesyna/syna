import { useState } from 'react'
import type { FormEvent, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { DialogFooter } from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { useCreateCapture } from './api'
import type { Capture, CaptureDraft } from './api'
import { LIMITS, hasContent, toBody } from './draft'

interface CaptureFormProps {
  initial?: Partial<Record<keyof typeof LIMITS, string>>
  onSaved: (capture: Capture) => void
  /** Buttons placed before the save button, such as Cancel. */
  secondary?: ReactNode
  /** Set when the form is the whole window: the fields start with the link or the text. */
  client?: CaptureDraft['client']
}

/**
 * What to keep: a link, a title, some pasted text, a note. Any one is enough. A link on its
 * own is read by the server afterwards; ⌘↵ saves from any field.
 */
export function CaptureForm({ initial = {}, onSaved, secondary, client }: CaptureFormProps) {
  const { t } = useTranslation('capture')
  const [url, setUrl] = useState(initial.url ?? '')
  const [title, setTitle] = useState(initial.title ?? '')
  const [text, setText] = useState(initial.text ?? '')
  const [note, setNote] = useState(initial.note ?? '')
  const create = useCreateCapture()
  const values = { url, title, text, note }
  const ready = hasContent(values)

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (!ready || create.isPending) return
    create.mutate({ ...toBody(values), client: client ?? 'web' }, { onSuccess: onSaved })
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <form onSubmit={submit} onKeyDown={onKeyDown} noValidate className="flex min-h-0 flex-col">
      <div className="min-h-0 space-y-4 overflow-y-auto px-5 pt-4 pb-5">
        {create.isError ? (
          <FormAlert>
            {isApiError(create.error, 429) ? t('form.tooFast') : errorMessage(create.error)}
          </FormAlert>
        ) : null}
        <FormField label={t('form.url')} help={t('form.urlHelp')}>
          <Input
            autoFocus={!initial.url}
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            value={url}
            maxLength={LIMITS.url}
            placeholder="https://"
            onChange={(event) => setUrl(event.target.value)}
          />
        </FormField>
        <FormField label={t('form.title')}>
          <Input
            value={title}
            maxLength={LIMITS.title}
            placeholder={t('form.titlePlaceholder')}
            onChange={(event) => setTitle(event.target.value)}
          />
        </FormField>
        <FormField label={t('form.text')} help={t('form.textHelp')}>
          <Textarea
            rows={3}
            value={text}
            maxLength={LIMITS.text}
            onChange={(event) => setText(event.target.value)}
          />
        </FormField>
        <FormField label={t('form.note')}>
          <Textarea
            rows={2}
            value={note}
            maxLength={LIMITS.note}
            placeholder={t('form.notePlaceholder')}
            onChange={(event) => setNote(event.target.value)}
          />
        </FormField>
      </div>
      <DialogFooter className="items-center">
        <span className="mr-auto hidden items-center gap-1 text-xs text-fg-subtle sm:inline-flex">
          <Kbd>{modKeyLabel()}</Kbd>
          <Kbd>↵</Kbd>
          {t('form.shortcut')}
        </span>
        {secondary}
        <Button type="submit" variant="primary" disabled={!ready} loading={create.isPending}>
          {t('form.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
