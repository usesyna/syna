import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useToast } from '@/lib/toast'
import { useMyStatus, useSetStatus } from '../api'
import { EmojiPicker } from '../emoji/EmojiPicker'

type Until = 'never' | '30m' | '1h' | '4h' | 'today' | 'week'

function expiry(until: Until): string | null {
  const now = new Date()
  switch (until) {
    case '30m':
      return new Date(now.getTime() + 30 * 60_000).toISOString()
    case '1h':
      return new Date(now.getTime() + 3600_000).toISOString()
    case '4h':
      return new Date(now.getTime() + 4 * 3600_000).toISOString()
    case 'today': {
      const end = new Date(now)
      end.setHours(23, 59, 59, 0)
      return end.toISOString()
    }
    case 'week': {
      const end = new Date(now)
      end.setDate(end.getDate() + ((7 - end.getDay()) % 7))
      end.setHours(23, 59, 59, 0)
      return end.toISOString()
    }
    default:
      return null
  }
}

const SUGGESTIONS = [
  { emoji: '\u{1F4C5}', key: 'meeting', until: '1h' },
  { emoji: '\u{1F3AF}', key: 'focus', until: '4h' },
  { emoji: '\u{1F912}', key: 'sick', until: 'today' },
  { emoji: '\u{1F334}', key: 'vacation', until: 'never' },
] as const

/** The status shown next to the person's name: a few words, an emoji, an end. */
export function StatusDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const current = useMyStatus().data
  const setStatus = useSetStatus()
  const [emoji, setEmoji] = useState(current?.emoji || '\u{1F4AC}')
  const [text, setText] = useState(current?.text ?? '')
  const [until, setUntil] = useState<Until>('today')

  function submit(event: FormEvent) {
    event.preventDefault()
    setStatus.mutate(
      { text: text.trim(), emoji, expires_at: expiry(until) },
      {
        onSuccess: () => {
          notify({ title: t('status.saved') })
          onClose()
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-110">
        <form onSubmit={submit}>
          <DialogHeader title={t('status.title')} />
          <DialogBody className="grid gap-4">
            {setStatus.isError ? <FormAlert>{errorMessage(setStatus.error)}</FormAlert> : null}
            <FormField label={t('status.text')}>
              <span className="flex gap-2">
                <EmojiPicker onPick={setEmoji} side="bottom" align="start">
                  <Button aria-label={t('status.emoji')} className="w-10 px-0 text-lg">
                    {emoji}
                  </Button>
                </EmojiPicker>
                <Input
                  autoFocus
                  value={text}
                  maxLength={100}
                  placeholder={t('status.placeholder')}
                  onChange={(event) => setText(event.target.value)}
                />
              </span>
            </FormField>
            <div className="flex flex-wrap gap-1.5">
              {SUGGESTIONS.map((suggestion) => (
                <Button
                  key={suggestion.key}
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEmoji(suggestion.emoji)
                    setText(t(`status.suggestions.${suggestion.key}`))
                    setUntil(suggestion.until)
                  }}
                >
                  <span aria-hidden>{suggestion.emoji}</span>
                  {t(`status.suggestions.${suggestion.key}`)}
                </Button>
              ))}
            </div>
            <FormField label={t('status.clearAfter')}>
              <Select value={until} onChange={(event) => setUntil(event.target.value as Until)}>
                {(['30m', '1h', '4h', 'today', 'week', 'never'] as const).map((value) => (
                  <option key={value} value={value}>
                    {t(`status.until.${value}`)}
                  </option>
                ))}
              </Select>
            </FormField>
          </DialogBody>
          <DialogFooter>
            {current ? (
              <Button
                className="mr-auto"
                variant="ghost"
                onClick={() =>
                  setStatus.mutate(null, {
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
            <Button onClick={onClose}>{t('composer.cancel')}</Button>
            <Button
              type="submit"
              variant="primary"
              loading={setStatus.isPending}
              disabled={!text.trim()}
            >
              {t('status.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
