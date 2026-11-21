import { ArrowRight, Columns2, List, RotateCcw, Workflow } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { Popover, PopoverClose, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { useRestoreRevisionBlock, useRevisionComparison } from '../api'
import type { RevisionBlockChange, RevisionBlockPreview, useRevisions } from '../api'
import { fullDate } from '../time'
import { attribution, versionName } from './versionLabels'

export interface ComparisonSelection {
  from: string
  to: string | null
}

const WIDE_COMPARISON = '(min-width: 1180px)'
const tones = { added: 'success', removed: 'danger', changed: 'warning' } as const
const changes = ['added', 'removed', 'changed'] as const

export function RevisionComparison({
  pageId,
  canEdit,
  revisions,
  selection,
  onSelectionChange,
}: {
  pageId: string
  canEdit: boolean
  revisions: ReturnType<typeof useRevisions>
  selection: ComparisonSelection
  onSelectionChange: (selection: ComparisonSelection) => void
}) {
  const { t, i18n } = useTranslation('pages')
  const [mode, setMode] = useState<'inline' | 'split'>('inline')
  const wide = useMediaQuery(WIDE_COMPARISON)
  const split = wide && mode === 'split'
  const comparison = useRevisionComparison(pageId, selection.from, selection.to)
  const options = (revisions.data ?? []).map((revision) => ({
    id: revision.id,
    label: t('versions.revisionOption', {
      name: versionName(revision, t),
      date: fullDate(revision.created_at, i18n.language),
    }),
  }))
  const fromLabel = options.find((option) => option.id === selection.from)?.label
  const toLabel = selection.to
    ? options.find((option) => option.id === selection.to)?.label
    : t('versions.current')
  const rows = comparison.data?.rows ?? []
  const counts = { added: 0, removed: 0, changed: 0 }
  for (const row of rows) {
    if (row.kind !== 'same') counts[row.kind]++
  }

  return (
    <div className="paper min-w-0 flex-1 overflow-y-auto text-fg">
      <div className={cn('mx-auto px-4 py-5 sm:px-8', !split && 'max-w-220')}>
        {comparison.data && !comparison.isError && (
          <h1 className="mb-4 font-display text-2xl leading-tight font-bold tracking-display">
            {comparison.data.title}
          </h1>
        )}
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex min-w-0 flex-1 items-end gap-2">
            <label className="grid min-w-0 flex-1 gap-1 text-sm font-semibold text-fg-muted">
              {t('versions.from')}
              <Select
                value={selection.from}
                onChange={(event) =>
                  onSelectionChange({ ...selection, from: event.currentTarget.value })
                }
              >
                {options.map((option) => (
                  <option key={option.id} value={option.id} disabled={option.id === selection.to}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </label>
            <ArrowRight aria-hidden className="mb-2 shrink-0 text-fg-subtle" />
            <label className="grid min-w-0 flex-1 gap-1 text-sm font-semibold text-fg-muted">
              {t('versions.to')}
              <Select
                value={selection.to ?? ''}
                onChange={(event) =>
                  onSelectionChange({ ...selection, to: event.currentTarget.value || null })
                }
              >
                <option value="">{t('versions.current')}</option>
                {options.map((option) => (
                  <option key={option.id} value={option.id} disabled={option.id === selection.from}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          {wide && (
            <SegmentedControl
              label={t('versions.layout')}
              value={mode}
              onValueChange={setMode}
              options={[
                { value: 'inline', label: t('versions.inline'), icon: <List aria-hidden /> },
                { value: 'split', label: t('versions.split'), icon: <Columns2 aria-hidden /> },
              ]}
            />
          )}
        </div>
        {comparison.isPending ? (
          <div aria-busy className="mt-5 grid gap-3">
            <span className="sr-only">{t('versions.comparing')}</span>
            <Skeleton className="w-3/4" />
            <Skeleton className="w-5/6" />
          </div>
        ) : comparison.isError ? (
          <LoadError error={comparison.error} onRetry={comparison.refetch} />
        ) : (
          <>
            <div className="my-4 flex flex-wrap gap-2" aria-live="polite">
              {changes.map((kind) =>
                counts[kind] ? (
                  <Badge key={kind} tone={tones[kind]}>
                    {t(`versions.${kind}Count`, { count: counts[kind] })}
                  </Badge>
                ) : null,
              )}
              {!changes.some((kind) => counts[kind]) && (
                <p className="text-sm text-fg-muted">{t('versions.noChanges')}</p>
              )}
            </div>
            {split && (
              <div className="mb-2 grid grid-cols-2 gap-2 border-b border-border pb-2 text-sm font-semibold">
                <span>{fromLabel}</span>
                <span>{toLabel}</span>
              </div>
            )}
            <ol className="grid gap-2" aria-label={t('versions.blocks')}>
              {rows.map((row) => (
                <ComparisonRow
                  key={row.id}
                  row={row}
                  split={split}
                  restore={
                    canEdit && comparison.data.current_version !== null
                      ? {
                          pageId,
                          revisionId: selection.from,
                          baseVersion: comparison.data.current_version,
                          refresh: comparison.refetch,
                        }
                      : undefined
                  }
                />
              ))}
            </ol>
            <p className="mt-4 flex items-start gap-2 text-sm text-fg-muted">
              <Workflow aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
              {t('versions.livingExcluded')}
            </p>
          </>
        )}
      </div>
    </div>
  )
}

type RestoreContext = {
  pageId: string
  revisionId: string
  baseVersion: number
  refresh: () => void
}

function ComparisonRow({
  row,
  split,
  restore,
}: {
  row: RevisionBlockChange
  split: boolean
  restore?: RestoreContext
}) {
  const { t, i18n } = useTranslation('pages')
  const by = row.author && attribution(row.author.name, row.author.agent, t)
  const before = row.before
  const after = row.after
  const textChanged = before && after && before.text !== after.text
  const matchingPreviews =
    row.kind === 'changed' &&
    before?.type === after?.type &&
    before?.text === after?.text &&
    before?.checked === after?.checked

  return (
    <li
      className={cn(
        'min-w-0 rounded-sm',
        row.kind !== 'same' && 'border border-border p-2.5',
        row.kind === 'added' && 'border-l-success',
        row.kind === 'removed' && 'border-l-danger',
        row.kind === 'changed' && 'border-l-warning',
      )}
    >
      {split ? (
        <div className="grid grid-cols-2 gap-2">
          <SplitCell
            block={before}
            tone={row.kind === 'removed' || row.kind === 'changed' ? 'old' : undefined}
          />
          <SplitCell
            block={after}
            tone={row.kind === 'added' || row.kind === 'changed' ? 'new' : undefined}
          />
        </div>
      ) : row.kind === 'changed' &&
        before &&
        after &&
        textChanged &&
        before.type === after.type &&
        before.checked === after.checked ? (
        <BlockPreview block={after}>
          <InlineText before={before.text} after={after.text} />
        </BlockPreview>
      ) : row.kind === 'changed' && before && after && !matchingPreviews ? (
        <div className="grid gap-1">
          <BlockPreview block={before} tone="old" />
          <BlockPreview block={after} tone="new" />
        </div>
      ) : (
        <BlockPreview
          block={(after ?? before)!}
          tone={row.kind === 'removed' ? 'old' : row.kind === 'added' ? 'new' : undefined}
        />
      )}
      {matchingPreviews && !row.moved && (
        <p className="mt-1 text-xs text-fg-muted">{t('versions.settingsChanged')}</p>
      )}
      {(row.kind !== 'same' || (restore && row.can_restore_section)) && (
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
          {row.kind !== 'same' && <Badge tone={tones[row.kind]}>{t(`versions.${row.kind}`)}</Badge>}
          {row.moved && <span>{t('versions.blockMoved')}</span>}
          {row.author && (
            <span>
              {by
                ? t('versions.changedBy', { by, when: fullDate(row.author.at, i18n.language) })
                : t('versions.checkpoint', { when: fullDate(row.author.at, i18n.language) })}
            </span>
          )}
          {restore && (row.can_restore || row.can_restore_section) && (
            <div className="ml-auto flex flex-wrap gap-1">
              {row.can_restore && <RestoreAction context={restore} blockId={row.id} />}
              {row.can_restore_section && (
                <RestoreAction context={restore} blockId={row.id} section />
              )}
            </div>
          )}
        </div>
      )}
    </li>
  )
}

function SplitCell({ block, tone }: { block?: RevisionBlockPreview | null; tone?: 'old' | 'new' }) {
  return block ? (
    <div
      className={cn(
        'min-w-0 rounded-sm p-2',
        tone === 'old' && 'bg-danger-soft',
        tone === 'new' && 'bg-success-soft',
      )}
    >
      <BlockPreview block={block} />
    </div>
  ) : (
    <div aria-hidden className="rounded-sm border border-dashed border-border-control" />
  )
}

function BlockPreview({
  block,
  tone,
  children,
}: {
  block: RevisionBlockPreview
  tone?: 'old' | 'new'
  children?: React.ReactNode
}) {
  const { t } = useTranslation('pages')
  return (
    <div
      className={cn(
        'whitespace-pre-wrap wrap-anywhere',
        block.type === 'heading' && 'text-lg font-semibold',
      )}
    >
      {block.checked != null && (
        <span className="mr-2 text-xs font-semibold text-fg-muted">
          {block.checked ? t('versions.checked') : t('versions.unchecked')}
        </span>
      )}
      {children ??
        (tone === 'old' ? (
          <del className="rounded-xs bg-danger-soft text-danger-text">
            {block.text || blockLabel(block.type, t)}
          </del>
        ) : tone === 'new' ? (
          <ins className="rounded-xs bg-success-soft text-success-text no-underline">
            {block.text || blockLabel(block.type, t)}
          </ins>
        ) : (
          block.text || blockLabel(block.type, t)
        ))}
    </div>
  )
}

function blockLabel(type: string, t: ReturnType<typeof useTranslation<'pages'>>['t']) {
  if (type === 'paragraph') return t('versions.emptyBlock')
  if (['image', 'video', 'audio', 'file'].includes(type)) return t('versions.mediaBlock')
  if (['databaseView', 'whiteboard', 'childPages'].includes(type))
    return t('versions.embeddedBlock')
  return t('versions.block')
}

/** Keep matching words around the edit readable inline. */
function InlineText({ before, after }: { before: string; after: string }) {
  const oldWords = before.split(/(\s+)/)
  const newWords = after.split(/(\s+)/)
  const shared = Math.min(oldWords.length, newWords.length)
  let start = 0
  while (start < shared && oldWords[start] === newWords[start]) start++
  let end = 0
  while (end < shared - start && oldWords.at(-1 - end) === newWords.at(-1 - end)) end++
  return (
    <>
      {oldWords.slice(0, start).join('')}
      <del className="rounded-xs bg-danger-soft text-danger-text">
        {oldWords.slice(start, oldWords.length - end).join('')}
      </del>
      <ins className="rounded-xs bg-success-soft text-success-text no-underline">
        {newWords.slice(start, newWords.length - end).join('')}
      </ins>
      {oldWords.slice(oldWords.length - end).join('')}
    </>
  )
}

function RestoreAction({
  context,
  blockId,
  section = false,
}: {
  context: RestoreContext
  blockId: string
  section?: boolean
}) {
  const { t } = useTranslation('pages')
  const [open, setOpen] = useState(false)
  const restore = useRestoreRevisionBlock(context.pageId, context.revisionId)
  const notify = useToast()
  const label = t(section ? 'versions.restoreSection' : 'versions.restoreBlock')
  const stale = restore.error instanceof ApiError && restore.error.code === 'page.revision_stale'
  const error = restore.error instanceof ApiError ? restore.error.code : undefined
  const message =
    error === 'page.revision_stale'
      ? t('versions.stale')
      : error === 'page.revision_level'
        ? t('versions.restoreLevel')
        : error === 'page.revision_block_position'
          ? t('versions.restorePosition')
          : error === 'page.revision_block_unchanged'
            ? t('versions.alreadyCurrent')
            : error === 'page.revision_block_not_found' ||
                error === 'page.revision_block_unavailable'
              ? t('versions.blockUnavailable')
              : errorMessage(restore.error)

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="xs" variant="ghost" onClick={() => restore.reset()}>
          <RotateCcw aria-hidden className={iconSm} />
          {label}
        </Button>
      </PopoverTrigger>
      <PopoverContent aria-label={label} align="end" className="z-(--z-menu)">
        <p className="font-semibold text-fg">
          {t(section ? 'versions.confirmSection' : 'versions.confirmBlock')}
        </p>
        <p className="my-2 text-fg-muted">
          {t(section ? 'versions.restoreSectionHelp' : 'versions.restoreBlockHelp')}
        </p>
        {restore.isError && <FormAlert>{message}</FormAlert>}
        <div className="mt-3 flex flex-wrap justify-end gap-1">
          <PopoverClose asChild>
            <Button size="sm" variant="ghost">
              {t('versions.cancel')}
            </Button>
          </PopoverClose>
          {stale ? (
            <Button
              size="sm"
              onClick={() => {
                setOpen(false)
                context.refresh()
              }}
            >
              {t('versions.refresh')}
            </Button>
          ) : (
            <Button
              variant="primary"
              size="sm"
              loading={restore.isPending}
              onClick={() =>
                restore.mutate(
                  { block_id: blockId, base_version: context.baseVersion, section },
                  {
                    onSuccess: () => {
                      setOpen(false)
                      notify({
                        title: t(section ? 'versions.sectionRestored' : 'versions.blockRestored'),
                      })
                    },
                  },
                )
              }
            >
              {t('versions.confirmRestore')}
            </Button>
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}
