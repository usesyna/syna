import { useMutation, useQueryClient } from '@tanstack/react-query'
import { History } from 'lucide-react'
import { Fragment, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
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
import { iconXs } from '@/components/ui/icon'
import { Textarea } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { memoryKeys } from './api'

export type DerivedSource = Schemas['DerivedSource']

/** What a summary (a page or a fact) tells every reader of itself. */
export interface SummaryFlags {
  needs_redo?: boolean | null
  possibly_stale?: boolean | null
}

export function isOutdated(item: SummaryFlags): boolean {
  return Boolean(item.needs_redo || item.possibly_stale)
}

/** Why a summary may no longer hold, in one sentence or two. */
export function useOutdatedReasons() {
  const { t } = useTranslation('memories')
  return (item: SummaryFlags & { redo_requested_by_agent?: boolean | null }) =>
    [
      item.needs_redo
        ? item.redo_requested_by_agent
          ? t('summary.redoByAgent')
          : t('summary.redoByPerson')
        : null,
      item.possibly_stale ? t('summary.stale') : null,
    ]
      .filter(Boolean)
      .join(' ')
}

/**
 * A summary someone asked to redo, or written before one of its sources changed. Ask
 * names it "unverified, may be outdated" (`unverified`), lists say it may be outdated.
 */
export function OutdatedMark({
  item,
  unverified = false,
  className,
}: {
  item: SummaryFlags
  unverified?: boolean
  className?: string
}) {
  const { t } = useTranslation('memories')
  const reasons = useOutdatedReasons()
  if (!isOutdated(item)) return null
  return (
    <span
      title={reasons(item)}
      className={cn(
        'inline-flex items-center gap-1 text-xs font-medium whitespace-nowrap text-warning-text',
        className,
      )}
    >
      <History aria-hidden className={cn(iconXs, 'shrink-0')} />
      {unverified ? t('summary.unverifiedOutdated') : t('summary.outdated')}
      <span className="sr-only">: {reasons(item)}</span>
    </span>
  )
}

/** "Derived from" and the sources the reader can open, each rendered by `link`. */
export function DerivedFrom({
  sources,
  link,
  className,
}: {
  /** Missing on what was saved before summaries were known. */
  sources: DerivedSource[] | undefined
  link: (source: DerivedSource, title: string) => ReactNode
  className?: string
}) {
  const { t } = useTranslation('memories')
  if (!sources?.length) return null
  return (
    <p
      className={cn(
        'flex min-w-0 flex-wrap items-center gap-x-1 text-xs text-fg-subtle',
        className,
      )}
    >
      <span>{t('summary.derivedFrom')}</span>
      {sources.map((source, index) => (
        <Fragment key={source.item_id}>
          {index ? <span aria-hidden>,</span> : null}
          {link(source, source.title?.trim() || t('summary.sources.untitled'))}
        </Fragment>
      ))}
    </p>
  )
}

export type RedoTarget = { kind: 'page'; id: string } | { kind: 'fact'; id: string }

/** Asks for a page or a fact to be written again: a signal every reader sees. */
export function RedoDialog({
  target,
  open,
  onOpenChange,
}: {
  target: RedoTarget
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        {open ? <RedoForm target={target} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function RedoForm({ target, onDone }: { target: RedoTarget; onDone: () => void }) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const queryClient = useQueryClient()
  const [note, setNote] = useState('')

  const send = useMutation({
    mutationFn: async () => {
      const body = { note: note.trim() || null }
      if (target.kind === 'page') {
        await unwrap(
          api.POST('/api/v1/pages/{page_id}/summary/redo', {
            params: { path: { page_id: target.id } },
            body,
          }),
        )
      } else {
        await unwrap(
          api.POST('/api/v1/memory/items/{item_id}/redo', {
            params: { path: { item_id: target.id } },
            body,
          }),
        )
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all })
      void queryClient.invalidateQueries({ queryKey: ['pages', 'summary'] })
      void queryClient.invalidateQueries({ queryKey: ['search'] })
      void queryClient.invalidateQueries({ queryKey: ['ask', 'conversation'] })
      notify({ title: t('summary.redo.sent') })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    send.mutate()
  }

  return (
    <form onSubmit={submit}>
      <DialogHeader title={t('summary.redo.title')} />
      <DialogBody className="space-y-4">
        <DialogDescription>{t('summary.redo.lead')}</DialogDescription>
        <FormField label={t('summary.redo.note')} optional help={t('summary.redo.noteHelp')}>
          <Textarea
            rows={3}
            maxLength={500}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </FormField>
        {send.isError ? <FormAlert>{errorMessage(send.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={send.isPending}>
          {t('summary.redo.submit')}
        </Button>
      </DialogFooter>
    </form>
  )
}
