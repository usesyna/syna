import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { History, ScanText, X } from 'lucide-react'
import { Fragment, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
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
import { iconSm, iconXs } from '@/components/ui/icon'
import { SearchField, Textarea } from '@/components/ui/Input'
import { Spinner } from '@/components/ui/Spinner'
import { suggestionPlace, useDebouncedValue, useSuggestions } from '@/features/search/api'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { memoryKeys } from './api'
import { ItemIcon } from './marks'

export type DerivedSource = Schemas['DerivedSource']
export type Summary = Schemas['SummaryOut']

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

/** The text comes from a scan or a photo: a letter or a digit may have been misread. */
export function ScanMark({ className }: { className?: string }) {
  const { t } = useTranslation('memories')
  return (
    <span
      title={t('scan.help')}
      className={cn(
        'inline-flex items-center gap-1 text-xs whitespace-nowrap text-fg-subtle',
        className,
      )}
    >
      <ScanText aria-hidden className={cn(iconXs, 'shrink-0')} />
      {t('scan.label')}
      <span className="sr-only">: {t('scan.help')}</span>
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

/**
 * What a memory item is a summary of itself: a fact, or the page it mirrors (read through
 * the page, whose flags every reader of it sees). Null for anything else, a whiteboard too.
 */
export function summaryTargetOf(item: {
  id: string
  kind: string
  source_type: string
  external_id?: string | null
}): RedoTarget | null {
  if (item.kind === 'fact') return { kind: 'fact', id: item.id }
  if (item.kind === 'page' && item.source_type !== 'whiteboard' && item.external_id) {
    return { kind: 'page', id: item.external_id }
  }
  return null
}

export function summaryKey(target: RedoTarget) {
  return target.kind === 'page'
    ? (['pages', 'summary', target.id] as const)
    : ([...memoryKeys.all, 'summary', target.id] as const)
}

/** A page or a fact as a summary: its sources the reader opens, a redo asked, a source changed. */
export function useSummary(target: RedoTarget, enabled = true) {
  return useQuery({
    queryKey: summaryKey(target),
    queryFn: () =>
      target.kind === 'page'
        ? unwrap(
            api.GET('/api/v1/pages/{page_id}/summary', {
              params: { path: { page_id: target.id } },
            }),
          )
        : unwrap(
            api.GET('/api/v1/memory/items/{item_id}/summary', {
              params: { path: { item_id: target.id } },
            }),
          ),
    enabled,
  })
}

function useSummaryChanged(target: RedoTarget) {
  const queryClient = useQueryClient()
  return (summary?: Summary) => {
    if (summary) queryClient.setQueryData(summaryKey(target), summary)
    else void queryClient.invalidateQueries({ queryKey: summaryKey(target) })
    if (target.kind === 'fact') {
      void queryClient.invalidateQueries({ queryKey: memoryKeys.item(target.id) })
    }
    void queryClient.invalidateQueries({ queryKey: ['search'] })
    void queryClient.invalidateQueries({ queryKey: ['ask', 'conversation'] })
  }
}

/** Why a change of a summary failed: it changed meanwhile, or what the server says. */
export function useSummaryError() {
  const { t } = useTranslation('memories')
  return (error: unknown) => (isApiError(error, 409) ? t('summary.changed') : errorMessage(error))
}

/**
 * A person confirms the summary as they were shown it (`revision`): the server refuses
 * when a redo was asked or a source changed since, and the summary is read again.
 */
export function useConfirmSummary(target: RedoTarget) {
  const changed = useSummaryChanged(target)
  return useMutation({
    mutationFn: (revision: string) =>
      target.kind === 'page'
        ? unwrap(
            api.POST('/api/v1/pages/{page_id}/summary/confirm', {
              params: { path: { page_id: target.id } },
              body: { revision },
            }),
          )
        : unwrap(
            api.POST('/api/v1/memory/items/{item_id}/confirm', {
              params: { path: { item_id: target.id } },
              body: { revision },
            }),
          ),
    onSuccess: (summary) => changed(summary),
    onError: () => changed(),
  })
}

function useSetSources(target: RedoTarget) {
  const changed = useSummaryChanged(target)
  return useMutation({
    mutationFn: ({ sourceIds, revision }: { sourceIds: string[]; revision: string }) => {
      const body = { source_ids: sourceIds, revision }
      return target.kind === 'page'
        ? unwrap(
            api.PUT('/api/v1/pages/{page_id}/summary/sources', {
              params: { path: { page_id: target.id } },
              body,
            }),
          )
        : unwrap(
            api.PUT('/api/v1/memory/items/{item_id}/summary/sources', {
              params: { path: { item_id: target.id } },
              body,
            }),
          )
    },
    onSuccess: (summary) => changed(summary),
    onError: (error) => {
      if (isApiError(error, 409)) changed()
    },
  })
}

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
            autoFocus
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

/**
 * Edits what a page or a fact was derived from. The list starts from the summary as it was
 * loaded, and saving it is refused if the summary changed since: nothing added meanwhile
 * is replaced unseen.
 */
export function SourcesDialog({
  target,
  workspaceId,
  summary,
  open,
  onOpenChange,
}: {
  target: RedoTarget
  workspaceId: string
  summary: Summary | undefined
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('memories')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        {!open ? null : summary ? (
          <SourcesForm
            target={target}
            workspaceId={workspaceId}
            summary={summary}
            onDone={() => onOpenChange(false)}
          />
        ) : (
          <>
            <DialogHeader
              title={t(
                target.kind === 'page' ? 'summary.sources.title' : 'summary.sources.factTitle',
              )}
            />
            <DialogBody className="flex items-center gap-2 text-sm text-fg-subtle">
              <Spinner />
              {t('summary.sources.loading')}
            </DialogBody>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

interface Picked {
  item_id: string
  title: string | null
  kind: DerivedSource['kind']
  source_type: string
}

const TYPING_MS = 150

function SourcesForm({
  target,
  workspaceId,
  summary,
  onDone,
}: {
  target: RedoTarget
  workspaceId: string
  summary: Summary
  onDone: () => void
}) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const failure = useSummaryError()
  const save = useSetSources(target)
  // What the list was loaded as: a save is refused once the summary changed since.
  const [loaded] = useState(() => ({
    sources: summary.derived_from ?? [],
    revision: summary.revision,
  }))
  const [picked, setPicked] = useState<Picked[]>(loaded.sources)
  const [query, setQuery] = useState('')
  const typed = useDebouncedValue(query, TYPING_MS)
  const isPage = target.kind === 'page'
  const results = useSuggestions({
    q: typed,
    workspaceId,
    // A fact is derived from sources and pages, never from another fact.
    kinds: isPage ? ['source', 'fact', 'page'] : ['source', 'page'],
    limit: 8,
  })
  const chosen = new Set(picked.map((item) => item.item_id))
  const found = (results.data ?? []).filter(
    (item) =>
      !chosen.has(item.item_id) &&
      (isPage ? item.page_id !== target.id : item.item_id !== target.id),
  )

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(
          { sourceIds: picked.map((item) => item.item_id), revision: loaded.revision },
          {
            onSuccess: () => {
              notify({ title: t('summary.sources.saved') })
              onDone()
            },
          },
        )
      }}
    >
      <DialogHeader title={t(isPage ? 'summary.sources.title' : 'summary.sources.factTitle')} />
      <DialogBody className="space-y-4">
        <DialogDescription>
          {t(isPage ? 'summary.sources.lead' : 'summary.sources.factLead')}
        </DialogDescription>
        {picked.length ? (
          <ul className="grid gap-1">
            {picked.map((item) => {
              const title = item.title?.trim() || t('summary.sources.untitled')
              return (
                <li
                  key={item.item_id}
                  className="flex min-h-(--control-md) items-center gap-2 rounded-sm border border-border bg-subtle px-2.5 text-sm"
                >
                  <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
                  <span className="min-w-0 flex-1 truncate">{title}</span>
                  <button
                    type="button"
                    aria-label={t('summary.sources.remove', { title })}
                    onClick={() =>
                      setPicked((items) => items.filter((entry) => entry.item_id !== item.item_id))
                    }
                    className="grid size-5 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
                  >
                    <X aria-hidden className={iconXs} />
                  </button>
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="text-sm text-fg-subtle">{t('summary.sources.none')}</p>
        )}
        <div className="grid gap-1.5">
          <SearchField
            label={t('summary.sources.find')}
            placeholder={t('summary.sources.find')}
            value={query}
            onValueChange={setQuery}
          />
          {query.trim() ? (
            <ul
              aria-label={t('summary.sources.find')}
              aria-busy={results.isFetching}
              className="grid max-h-52 overflow-y-auto rounded-sm border border-border"
            >
              {found.map((item) => (
                <li key={item.item_id}>
                  <button
                    type="button"
                    onClick={() => {
                      setPicked((items) => [...items, item])
                      setQuery('')
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 px-2.5 py-1.5 text-left text-sm hover:bg-subtle focus-visible:bg-subtle"
                  >
                    <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
                    <span className="min-w-0 flex-1 truncate">{item.title}</span>
                    <span className="max-w-[40%] shrink-0 truncate text-xs text-fg-subtle">
                      {suggestionPlace(item, workspaceId)}
                    </span>
                  </button>
                </li>
              ))}
              {found.length === 0 ? (
                <li className="flex items-center gap-2 px-2.5 py-2 text-sm text-fg-subtle">
                  {results.isFetching ? <Spinner /> : null}
                  {results.isFetching
                    ? t('summary.sources.searching')
                    : t('summary.sources.nothing')}
                </li>
              ) : null}
            </ul>
          ) : null}
        </div>
        {save.isError ? <FormAlert>{failure(save.error)}</FormAlert> : null}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{tCommon('ui.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={save.isPending}>
          {t('summary.sources.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}
