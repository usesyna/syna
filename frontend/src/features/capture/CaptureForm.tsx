import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { ClipboardEvent, DragEvent, FormEvent, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { sendCapture } from '@/features/app/waiting'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { DialogFooter } from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { voiceName } from '@/features/conversations/voiceName'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import { newAttempt } from '@/lib/attempt'
import { mayKeep } from '@/lib/offline'
import { TOUCH, useMediaQuery } from '@/lib/useMediaQuery'
import { refreshInboxes, useCreateCapture } from './api'
import type { Capture, CaptureDraft } from './api'
import { AddToCapture, CaptureFiles } from './CaptureFiles'
import type { Begin } from './events'
import { LIMITS, MAX_FILES, hasContent, sizeOf, toBody, totalLimit } from './draft'

interface CaptureFormProps {
  initial?: Partial<Record<keyof typeof LIMITS, string>>
  /** Null when it was saved by an earlier try, and filed or deleted since. */
  onSaved: (capture: Capture | null) => void
  /** It is on the phone, in the app, until the server answers. */
  onWaiting?: () => void
  /** Buttons placed before the save button, such as Cancel. */
  secondary?: ReactNode
  /** Set when the form is the whole window: the fields start with the link or the text. */
  client?: CaptureDraft['client']
  /** What a widget of the phone was touched for. */
  begin?: Begin | null
}

/**
 * What to keep: a link, a title, some pasted text, a note, files. Any one is enough. A link on
 * its own is read by the server afterwards; ⌘↵ saves from any field. Under a finger it starts
 * from the note, and the rest is one tap away.
 */
export function CaptureForm({
  initial = {},
  onSaved,
  onWaiting,
  secondary,
  client,
  begin,
}: CaptureFormProps) {
  const { t } = useTranslation('capture')
  const touch = useMediaQuery(TOUCH)
  // The keyboard would cover the camera and the recording.
  const writing = !begin || begin.what === 'note'
  const maxBytes = useUploadLimit()
  const [draft, setDraft] = useState(() => ({
    url: initial.url ?? '',
    title: initial.title ?? '',
    text: initial.text ?? '',
    note: initial.note ?? '',
    files: [] as File[],
    // Changed with the rest: another try of the same capture is kept once.
    attempt: newAttempt(),
  }))
  const [refused, setRefused] = useState<string | null>(null)
  const [withLink, setWithLink] = useState(Boolean(initial.url))
  const [recording, setRecording] = useState(false)
  const create = useCreateCapture()
  const open = useRef(true)
  useEffect(() => {
    open.current = true
    return () => void (open.current = false)
  }, [])
  const queryClient = useQueryClient()
  // In the app it is on the phone before it leaves, so that closing the form does not lose it.
  const keep = useMutation({
    mutationFn: ({
      id,
      body,
      files,
    }: {
      id: string
      body: ReturnType<typeof toBody>
      files: File[]
    }) => sendCapture(id, body as Partial<typeof fields>, files, () => open.current),
    onSuccess: (capture) => (capture === 'waits' ? undefined : refreshInboxes(queryClient)),
  })
  const busy = create.isPending || keep.isPending
  const failure = create.error ?? keep.error
  const { files, attempt, ...fields } = draft
  // Not in the middle of a recording, which would be left out.
  const total = totalLimit(maxBytes)
  const tooMuch = sizeOf(files) > total
  const ready = !recording && !tooMuch && (hasContent(fields) || files.length > 0)

  const edit = (change: Partial<typeof draft>) =>
    setDraft((current) => ({ ...current, ...change, attempt: newAttempt() }))

  // A recording has its place from when it starts.
  function add(chosen: File[], room = MAX_FILES - files.length - Number(recording)) {
    if (!chosen.length || busy) return
    const fitting = chosen.filter((file) => file.size <= maxBytes)
    const taken = fitting.slice(0, Math.max(0, room))
    setRefused(
      fitting.length < chosen.length
        ? t('form.tooLarge', { limit: Math.round(maxBytes / 2 ** 20) })
        : taken.length < fitting.length
          ? t('form.tooMany', { count: MAX_FILES })
          : null,
    )
    if (taken.length) edit({ files: [...files, ...taken] })
  }

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (!ready || busy) return
    const body = toBody(fields)
    // A recording alone is called by its time, wherever it is filed.
    const name = files[0] && !hasContent(fields) ? voiceName(files[0].name, files[0].type) : null
    if (name) body.title = name
    if (onWaiting && mayKeep())
      return keep.mutate(
        { id: attempt, body, files },
        { onSuccess: (capture) => (capture === 'waits' ? onWaiting() : onSaved(capture)) },
      )
    create.mutate(
      { ...body, files, attempt_id: attempt, client: client ?? 'web' },
      { onSuccess: onSaved },
    )
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault()
      submit()
    }
  }

  function onPaste(event: ClipboardEvent) {
    const pasted = [...event.clipboardData.files]
    if (!pasted.length) return
    event.preventDefault()
    add(pasted)
  }

  function onDrop(event: DragEvent) {
    if (!event.dataTransfer.files.length) return
    event.preventDefault()
    add([...event.dataTransfer.files])
  }

  const link = (
    <FormField key="url" label={t('form.url')} help={t('form.urlHelp')}>
      <Input
        autoFocus={!initial.url}
        type="url"
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        value={fields.url}
        maxLength={LIMITS.url}
        placeholder="https://"
        onChange={(event) => edit({ url: event.target.value })}
      />
    </FormField>
  )
  const note = (
    <FormField key="note" label={t('form.note')}>
      <Textarea
        autoFocus={touch && !initial.url && writing}
        rows={touch ? 4 : 2}
        value={fields.note}
        maxLength={LIMITS.note}
        placeholder={t(touch ? 'form.notePlaceholderTouch' : 'form.notePlaceholder')}
        onChange={(event) => edit({ note: event.target.value })}
      />
    </FormField>
  )

  return (
    <form
      onSubmit={submit}
      onKeyDown={onKeyDown}
      onPaste={onPaste}
      onDragOver={(event) => event.dataTransfer.types.includes('Files') && event.preventDefault()}
      onDrop={onDrop}
      noValidate
      className="flex min-h-0 flex-col"
    >
      <div className="min-h-0 space-y-4 overflow-y-auto px-5 pt-4 pb-5">
        {failure && !busy ? (
          <FormAlert>
            {isApiError(failure, 429) ? t('form.tooFast') : errorMessage(failure)}
          </FormAlert>
        ) : null}
        {/* What changes while it is being sent would be lost. */}
        <fieldset disabled={busy} className="space-y-4">
          {touch ? note : link}
          {touch && withLink ? link : null}
          {!touch || initial.title ? (
            <FormField label={t('form.title')}>
              <Input
                value={fields.title}
                maxLength={LIMITS.title}
                placeholder={t('form.titlePlaceholder')}
                onChange={(event) => edit({ title: event.target.value })}
              />
            </FormField>
          ) : null}
          {!touch || initial.text ? (
            <FormField label={t('form.text')} help={t('form.textHelp')}>
              <Textarea
                rows={3}
                value={fields.text}
                maxLength={LIMITS.text}
                onChange={(event) => edit({ text: event.target.value })}
              />
            </FormField>
          ) : null}
          {touch ? null : note}
          {refused ? <FormAlert>{refused}</FormAlert> : null}
          {tooMuch ? (
            <FormAlert>{t('form.tooMuch', { limit: Math.round(total / 2 ** 20) })}</FormAlert>
          ) : null}
          <CaptureFiles
            files={files}
            onRemove={(gone) => edit({ files: files.filter((file) => file !== gone) })}
          />
          <AddToCapture
            begin={begin}
            touch={touch}
            full={files.length >= MAX_FILES}
            onFiles={(chosen) => add(chosen)}
            onVoice={(file) => add([file], 1)}
            recording={recording}
            onRecording={setRecording}
            onLink={touch && !withLink ? () => setWithLink(true) : undefined}
          />
        </fieldset>
      </div>
      <DialogFooter className="items-center">
        <span className="mr-auto hidden items-center gap-1 text-xs text-fg-subtle sm:inline-flex">
          <Kbd>{modKeyLabel()}</Kbd>
          <Kbd>↵</Kbd>
          {t('form.shortcut')}
        </span>
        {secondary}
        <Button type="submit" variant="primary" disabled={!ready} loading={busy}>
          {t('form.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
