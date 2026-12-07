import { History, Pencil, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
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
import { iconSm, iconXs } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { Spinner } from '@/components/ui/Spinner'
import { ItemIcon } from '@/features/memories/marks'
import {
  DerivedFrom,
  RedoDialog,
  isOutdated,
  useOutdatedReasons,
} from '@/features/memories/summary'
import type { DerivedSource } from '@/features/memories/summary'
import { suggestionPlace, useDebouncedValue, useSuggestions } from '@/features/search/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useConfirmPageSummary, usePageSummary, useSetPageSources } from '../api'
import type { PageOut } from '../api'

const TYPING_MS = 150

/** Where a source of a page opens: a page or a whiteboard as itself, anything else in the memory. */
export function sourceHref(workspaceSlug: string, source: DerivedSource): string {
  if (source.page_id) return `/pages/${source.page_id}`
  if (source.whiteboard_id) return `/whiteboards/${source.whiteboard_id}`
  return paths.memory(workspaceSlug, source.item_id)
}

/**
 * The page as a summary: a notice when it may be outdated (a redo was asked, or a source
 * changed after it was written), and the items it was derived from that the reader opens.
 */
export function PageSummary({
  page,
  workspace,
  canEdit,
  editingSources,
  onEditingSourcesChange,
  askingRedo,
  onAskingRedoChange,
}: {
  page: PageOut
  workspace: Workspace
  canEdit: boolean
  editingSources: boolean
  onEditingSourcesChange: (open: boolean) => void
  askingRedo: boolean
  onAskingRedoChange: (open: boolean) => void
}) {
  const { t } = useTranslation('memories')
  const notify = useToast()
  const reasons = useOutdatedReasons()
  const summary = usePageSummary(page.id).data
  const confirm = useConfirmPageSummary(page.id)
  const sources = summary?.derived_from ?? []

  return (
    <>
      {summary && isOutdated(summary) ? (
        <div
          role="status"
          className="mt-3 flex items-start gap-3 rounded-lg bg-warning-soft p-3 text-sm"
        >
          <History aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-warning-text')} />
          <div className="min-w-0">
            <p className="font-medium text-fg">{t('summary.pageTitle')}</p>
            <p className="mt-1 text-fg-muted">{reasons(summary)}</p>
            {summary.needs_redo && summary.redo_note ? (
              <blockquote className="mt-1.5 border-l-2 border-border-strong pl-2.5 break-words text-fg-muted">
                {summary.redo_note}
              </blockquote>
            ) : null}
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
              {canEdit ? (
                <Button
                  size="sm"
                  loading={confirm.isPending}
                  title={t('summary.confirmHelp')}
                  onClick={() =>
                    confirm.mutate(undefined, {
                      onSuccess: () => notify({ title: t('summary.confirmed') }),
                      onError: (error) =>
                        notify({
                          tone: 'error',
                          title: t('summary.failed'),
                          description: errorMessage(error),
                        }),
                    })
                  }
                >
                  {t('summary.confirm')}
                </Button>
              ) : null}
              <span className="text-xs text-fg-subtle">{t('summary.clears')}</span>
            </div>
          </div>
        </div>
      ) : null}

      {sources.length ? (
        <div className="mt-2 flex flex-wrap items-center gap-x-2">
          <DerivedFrom
            sources={sources}
            link={(source, title) => (
              <Link
                to={sourceHref(workspace.slug, source)}
                className="max-w-64 truncate rounded-xs font-medium text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
              >
                {title}
              </Link>
            )}
          />
          {canEdit ? (
            <button
              type="button"
              onClick={() => onEditingSourcesChange(true)}
              aria-label={t('summary.sources.edit')}
              title={t('summary.sources.edit')}
              className="grid size-(--control-xs) cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
            >
              <Pencil aria-hidden className={iconXs} />
            </button>
          ) : null}
        </div>
      ) : null}

      {canEdit ? (
        <SourcesDialog
          page={page}
          workspace={workspace}
          current={sources}
          open={editingSources}
          onOpenChange={onEditingSourcesChange}
        />
      ) : null}
      {canEdit ? (
        <RedoDialog
          target={{ kind: 'page', id: page.id }}
          open={askingRedo}
          onOpenChange={onAskingRedoChange}
        />
      ) : null}
    </>
  )
}

function SourcesDialog({
  page,
  workspace,
  current,
  open,
  onOpenChange,
}: {
  page: PageOut
  workspace: Workspace
  current: DerivedSource[]
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        {open ? (
          <SourcesForm
            page={page}
            workspace={workspace}
            current={current}
            onDone={() => onOpenChange(false)}
          />
        ) : null}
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

function SourcesForm({
  page,
  workspace,
  current,
  onDone,
}: {
  page: PageOut
  workspace: Workspace
  current: DerivedSource[]
  onDone: () => void
}) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const save = useSetPageSources(page.id)
  const [picked, setPicked] = useState<Picked[]>(current)
  const [query, setQuery] = useState('')
  const typed = useDebouncedValue(query, TYPING_MS)
  const results = useSuggestions({
    q: typed,
    workspaceId: workspace.id,
    kinds: ['source', 'fact', 'page'],
    limit: 8,
  })
  const chosen = new Set(picked.map((item) => item.item_id))
  const found = (results.data ?? []).filter(
    (item) => item.page_id !== page.id && !chosen.has(item.item_id),
  )

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate(
          picked.map((item) => item.item_id),
          {
            onSuccess: () => {
              notify({ title: t('summary.sources.saved') })
              onDone()
            },
          },
        )
      }}
    >
      <DialogHeader title={t('summary.sources.title')} />
      <DialogBody className="space-y-4">
        <DialogDescription>{t('summary.sources.lead')}</DialogDescription>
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
                      {suggestionPlace(item, workspace.id)}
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
        {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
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
