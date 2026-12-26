import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { useRetentionPreview } from './api'
import type { RetentionPreview, RetentionRule, RetentionTarget } from './api'
import { periodText } from './words'

const SHOWN = 6

/** What a rule would delete today and from where, before an admin types the name to start it. */
export function ConfirmRetention({
  target,
  rule,
  days,
  saving,
  onConfirm,
  onClose,
}: {
  target: RetentionTarget
  rule: RetentionRule | null
  days: number | null
  saving: boolean
  onConfirm: (typed: string) => Promise<void>
  onClose: () => void
}) {
  const { t } = useTranslation('retention')
  const { t: tCommon } = useTranslation()
  const preview = useRetentionPreview(target, rule)
  const [typed, setTyped] = useState('')
  const name = preview.data?.confirmation.trim()
  const valid = name !== undefined && typed.trim() === name
  return (
    <Dialog open onOpenChange={(open) => (open || saving ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={t('confirm.title', { period: periodText(t, days).toLowerCase() })} />
        <form
          onSubmit={(event) => {
            // The dialog is drawn inside the form that opened it.
            event.preventDefault()
            event.stopPropagation()
            if (valid && !saving) void onConfirm(typed)
          }}
        >
          <DialogBody className="grid gap-4">
            {preview.isPending ? <ListLoading rows={3} /> : null}
            {preview.isError ? (
              <LoadError error={preview.error} onRetry={() => void preview.refetch()} />
            ) : null}
            {preview.data ? (
              <>
                <Counts
                  preview={preview.data}
                  everywhere={target.kind === 'workspace'}
                  keeps={!rule || rule.keep_saved || rule.keep_used}
                />
                <DialogDescription asChild>
                  <ul className="grid gap-1.5 text-sm text-pretty text-fg-muted">
                    <li>{t('confirm.wait')}</li>
                    <li>{t('confirm.forGood')}</li>
                  </ul>
                </DialogDescription>
                <FormField label={t('confirm.type', { name })}>
                  <Input
                    value={typed}
                    autoComplete="off"
                    onChange={(event) => setTyped(event.target.value)}
                  />
                </FormField>
              </>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button disabled={saving}>{tCommon('ui.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="destructive" disabled={!valid} loading={saving}>
              {t('confirm.do')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function Counts({
  preview,
  everywhere,
  keeps,
}: {
  preview: RetentionPreview
  everywhere: boolean
  /** Whether some of what is counted may stay. */
  keeps: boolean
}) {
  const { t, i18n } = useTranslation('retention')
  const number = new Intl.NumberFormat(i18n.language)
  const { conversations, messages, files } = preview
  const rest = conversations.length - SHOWN
  return (
    <div className="grid gap-3">
      <p className="text-md font-semibold">
        {messages
          ? `${t('confirm.count', { count: messages })} ${
              files ? t('confirm.files', { count: files }) : t('confirm.noFiles')
            }`
          : t('confirm.none')}
      </p>
      {messages && keeps ? (
        <p className="text-sm text-pretty text-fg-muted">{t('confirm.fewer')}</p>
      ) : null}
      {everywhere && conversations.length ? (
        <ul
          aria-label={t('confirm.from')}
          className="divide-y divide-border rounded-md border border-border text-sm"
        >
          {conversations.slice(0, SHOWN).map((conversation) => (
            <li key={conversation.id} className="flex justify-between gap-4 px-3 py-2">
              <span className="min-w-0 truncate">
                {conversation.name ? `#${conversation.name}` : t('confirm.direct')}
              </span>
              <span className="shrink-0 text-fg-muted tabular-nums">
                {number.format(conversation.messages)}
              </span>
            </li>
          ))}
          {rest > 0 ? (
            <li className="px-3 py-2 text-fg-muted">{t('confirm.more', { count: rest })}</li>
          ) : null}
        </ul>
      ) : null}
      {everywhere ? (
        <p className="text-sm text-pretty text-fg-muted">{t('confirm.hidden')}</p>
      ) : null}
    </div>
  )
}
