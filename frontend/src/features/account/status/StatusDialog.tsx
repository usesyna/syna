import { Smile, X } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { EmojiPicker } from '@/features/conversations/emoji/EmojiPicker'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useClearStatus, useMyStatus, usePauseNotifications, useSetStatus } from './api'
import { DEFAULT_STATUS_EMOJI } from './PersonStatus'
import { browserTimeZone, CLEAR_AFTER, clearAfterMoment, toLocalInput } from './time'
import type { ClearAfter } from './time'

/** What a company knowledge tool's people usually say, and for how long. */
export const SUGGESTIONS = [
  { key: 'meeting', emoji: '\u{1F4C5}', clearAfter: '1h' },
  { key: 'focusing', emoji: '\u{1F3AF}', clearAfter: '2h' },
  { key: 'sick', emoji: '\u{1F912}', clearAfter: 'today' },
  { key: 'holiday', emoji: '\u{1F334}', clearAfter: 'never' },
  { key: 'remote', emoji: '\u{1F3E1}', clearAfter: 'today' },
] as const satisfies readonly { key: string; emoji: string; clearAfter: ClearAfter }[]

/** On a phone a dialog rises from the bottom as a sheet. */
export const phoneDialogClasses = cn(
  'top-auto right-(--shell-gap) bottom-(--sheet-bottom) left-(--shell-gap) w-auto max-w-none translate-x-0 translate-y-0',
  'max-h-[calc(100dvh-4.5rem)] overflow-y-auto',
  'data-[state=open]:anim-sheet-up data-[state=closed]:anim-sheet-up-out',
)

/** The moment the status should clear, or why it cannot be saved. */
function expiryOf(clearAfter: ClearAfter, custom: string): { at: Date | null } | { problem: true } {
  if (clearAfter !== 'custom') {
    return { at: clearAfterMoment(clearAfter, new Date(), browserTimeZone()) }
  }
  const at = custom ? new Date(custom) : null
  return at && at.getTime() > Date.now() ? { at } : { problem: true }
}

/** Sets, changes or clears the status shown next to the person's name. */
export function StatusDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const phone = useMediaQuery(PHONE)
  const current = useMyStatus().data?.status ?? null
  const setStatus = useSetStatus()
  const clearStatus = useClearStatus()
  const pause = usePauseNotifications()
  const [emoji, setEmoji] = useState(current?.emoji ?? '')
  const [text, setText] = useState(current?.text ?? '')
  const [clearAfter, setClearAfter] = useState<ClearAfter>(current?.expires_at ? 'custom' : 'today')
  const [custom, setCustom] = useState(
    current?.expires_at ? toLocalInput(new Date(current.expires_at)) : '',
  )
  const [pauseToo, setPauseToo] = useState(false)
  const [showProblem, setShowProblem] = useState(false)

  const expiry = expiryOf(clearAfter, custom)
  const empty = !text.trim() && !emoji
  const busy = setStatus.isPending || pause.isPending
  const failure = setStatus.error ?? pause.error ?? clearStatus.error

  function choose(suggestion: (typeof SUGGESTIONS)[number]) {
    setEmoji(suggestion.emoji)
    setText(t(`status.suggestions.${suggestion.key}`))
    setClearAfter(suggestion.clearAfter)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if ('problem' in expiry) {
      setShowProblem(true)
      return
    }
    try {
      await setStatus.mutateAsync({
        text: text.trim(),
        emoji: emoji || DEFAULT_STATUS_EMOJI,
        expires_at: expiry.at?.toISOString() ?? null,
      })
      if (pauseToo && expiry.at) await pause.mutateAsync(expiry.at)
      notify({ title: pauseToo && expiry.at ? t('status.savedAndPaused') : t('status.saved') })
      onClose()
    } catch {
      // Shown in the dialog.
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        aria-describedby={undefined}
        className={cn('w-110', phone && phoneDialogClasses)}
      >
        <form onSubmit={(event) => void submit(event)}>
          <DialogHeader title={current ? t('status.editTitle') : t('status.title')} />
          <DialogBody className="grid gap-4">
            {failure ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}
            <FormField label={t('status.text')}>
              <span className="flex gap-2">
                <EmojiPicker onPick={setEmoji} side="bottom" align="start" standardOnly>
                  <Button
                    aria-label={emoji ? t('status.emojiChosen', { emoji }) : t('status.emoji')}
                    className="w-10 shrink-0 px-0 text-lg"
                  >
                    {emoji ? (
                      <span aria-hidden className="leading-none">
                        {emoji}
                      </span>
                    ) : (
                      <Smile aria-hidden />
                    )}
                  </Button>
                </EmojiPicker>
                <span className="relative min-w-0 flex-1">
                  <Input
                    autoFocus={!phone}
                    value={text}
                    maxLength={100}
                    placeholder={t('status.placeholder')}
                    onChange={(event) => setText(event.target.value)}
                    className={cn(text && 'pr-9')}
                  />
                  {text || emoji ? (
                    <IconButton
                      size="xs"
                      label={t('status.empty')}
                      icon={<X aria-hidden />}
                      onClick={() => {
                        setText('')
                        setEmoji('')
                      }}
                      className="absolute top-1/2 right-1 -translate-y-1/2"
                    />
                  ) : null}
                </span>
              </span>
            </FormField>

            {text.trim() ? null : (
              <div role="group" aria-label={t('status.suggestionsLabel')} className="grid gap-0.5">
                <p className="text-xs font-semibold text-fg-subtle">
                  {t('status.suggestionsLabel')}
                </p>
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion.key}
                    type="button"
                    onClick={() => choose(suggestion)}
                    className="press flex min-h-9 w-full cursor-pointer items-center gap-2.5 rounded-md px-2 text-left text-sm text-fg transition-colors duration-(--duration-fast) hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    <span aria-hidden className="w-5 text-center leading-none">
                      {suggestion.emoji}
                    </span>
                    <span className="min-w-0 flex-1 truncate font-medium">
                      {t(`status.suggestions.${suggestion.key}`)}
                    </span>
                    <span className="shrink-0 text-xs text-fg-subtle">
                      {t(`status.clearAfter.${suggestion.clearAfter}`)}
                    </span>
                  </button>
                ))}
              </div>
            )}

            <div className="grid gap-3">
              <FormField label={t('status.clearAfterLabel')}>
                <Select
                  value={clearAfter}
                  onChange={(event) => {
                    const next = event.target.value as ClearAfter
                    setClearAfter(next)
                    if (next === 'custom' && !custom) {
                      setCustom(toLocalInput(new Date(Date.now() + 60 * 60_000)))
                    }
                  }}
                >
                  {CLEAR_AFTER.map((value) => (
                    <option key={value} value={value}>
                      {t(`status.clearAfter.${value}`)}
                    </option>
                  ))}
                </Select>
              </FormField>
              {clearAfter === 'custom' ? (
                <FormField
                  label={t('status.clearAt')}
                  error={showProblem && 'problem' in expiry ? t('status.clearAtPast') : undefined}
                >
                  <Input
                    type="datetime-local"
                    value={custom}
                    min={toLocalInput(new Date())}
                    onChange={(event) => setCustom(event.target.value)}
                  />
                </FormField>
              ) : null}
            </div>

            <Checkbox
              label={t('status.pauseToo')}
              checked={pauseToo && clearAfter !== 'never'}
              disabled={clearAfter === 'never'}
              onCheckedChange={(checked) => setPauseToo(checked === true)}
            />
          </DialogBody>
          <DialogFooter>
            {current ? (
              <Button
                className="mr-auto"
                variant="ghost"
                loading={clearStatus.isPending}
                onClick={() =>
                  clearStatus.mutate(undefined, {
                    onSuccess: () => {
                      notify({ title: t('status.cleared') })
                      onClose()
                    },
                  })
                }
              >
                {t('status.clear')}
              </Button>
            ) : null}
            <Button onClick={onClose}>{tCommon('ui.cancel')}</Button>
            <Button type="submit" variant="primary" loading={busy} disabled={empty}>
              {t('status.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
