import { useMutation } from '@tanstack/react-query'
import {
  ArrowUpRight,
  BadgeCheck,
  Ellipsis,
  Inbox,
  Flag,
  History,
  Maximize2,
  Pencil,
  RotateCcw,
  RotateCw,
  ShieldOff,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { OpenConversationButton } from '@/features/conversations/OpenConversation'
import { Button, IconButton, buttonVariants } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  MenuReturnFocus,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { iconSm, iconXs } from '@/components/ui/icon'
import { FileBlock, isFileItem } from '@/features/files/FileBlock'
import { BacklinkList } from '@/features/pages/Backlinks'
import { ItemResults } from '@/features/automations/ItemResults'
import { ShowInGraphItem } from '@/features/graph/ShowInGraph'
import { projectActivityEdited } from '@/features/projects/activityEvents'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDate, formatDateTime, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  useAudience,
  useBacklinks,
  useCanManage,
  useInvalidateMemory,
  useMemoryItem,
  useOptimisticItem,
  usePeopleNames,
} from './api'
import type { MemoryDetail as Detail, RelatedItem } from './api'
import { itemLabel, metaParts, plainText, provenanceKind, sourceInfo, sourceVars } from './describe'
import { useShortcuts } from './keys'
import { FactContradictions } from './FactContradictions'
import { LevelDialog } from './LevelDialog'
import { Markdown } from './Markdown'
import { MeetingBody } from './MeetingBody'
import { MeetingPrep } from './MeetingPrep'
import { isCalendarEvent } from './prep'
import { ItemIcon, ItemLevel, TrustMark, useSourceName, useTypeName } from './marks'
import { NoteDialog } from './NoteDialog'
import { ReportDialog } from './ReportDialog'
import {
  RedoDialog,
  SourcesDialog,
  useConfirmSummary,
  useOutdatedReasons,
  summaryTargetOf,
  useSummary,
  useSummaryError,
} from './summary'

interface MemoryDetailProps {
  itemId: string
  /** In the side panel of the list, or as a page of its own. */
  variant: 'panel' | 'page'
  /** Where a related item opens: in the panel, or as its page. */
  hrefFor: (itemId: string) => string
  onClose?: () => void
  /** Called as soon as the item goes to the trash, to offer an undo. */
  onTrashed?: (item: Detail) => void
  /** Whether single-key shortcuts act on this item. */
  shortcutsEnabled?: boolean
}

export function MemoryDetail({ itemId, ...props }: MemoryDetailProps) {
  const query = useMemoryItem(itemId)
  if (query.isPending) return <DetailSkeleton variant={props.variant} />
  if (query.isError) {
    return <LoadError error={query.error} onRetry={() => void query.refetch()} />
  }
  return <DetailBody item={query.data} {...props} />
}

/** The shape of the detail while it loads: header, a few lines of text, a section. */
function DetailSkeleton({ variant }: { variant: 'panel' | 'page' }) {
  const { t } = useTranslation()
  return (
    <div aria-busy className={cn('grid gap-3', variant === 'panel' ? 'px-4' : '')}>
      <span className="sr-only">{t('ui.loading')}</span>
      {/* Shaped like the panel head, so nothing moves when the memory arrives. */}
      <span
        className={cn('flex items-center', variant === 'panel' ? 'h-(--topbar-height)' : 'h-9')}
      >
        <Skeleton className="h-3 w-40" />
      </span>
      <Skeleton className={variant === 'page' ? 'h-8 w-3/4' : 'h-6 w-4/5'} />
      <Skeleton className="h-5 w-24" />
      <Skeleton className="mt-4 h-3 w-full" />
      <Skeleton className="h-3 w-11/12" />
      <Skeleton className="h-3 w-3/5" />
    </div>
  )
}

function Section({
  title,
  action,
  children,
}: {
  title: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section>
      <h3 className="mb-1.5 flex items-center gap-1 text-xs font-semibold text-fg-subtle">
        {title}
        {action}
      </h3>
      <div className="text-sm text-fg">{children}</div>
    </section>
  )
}

function DetailBody({
  item,
  variant,
  hrefFor,
  onClose,
  onTrashed,
  shortcutsEnabled = true,
}: Omit<MemoryDetailProps, 'itemId'> & { item: Detail }) {
  const me = useMe().data
  const { t, i18n } = useTranslation('memories')
  const { t: tFiles } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const notify = useToast()
  const invalidate = useInvalidateMemory()
  const sourceName = useSourceName()
  const typeName = useTypeName()
  const canManage = useCanManage(workspace, item.project_id)
  const project = useProjects(workspace.id).data?.find((entry) => entry.id === item.project_id)
  const [editing, setEditing] = useState(false)
  const [leveling, setLeveling] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [askingRedo, setAskingRedo] = useState(false)
  const [editingSources, setEditingSources] = useState(false)
  // Dialogs chosen in the menu open once it gave the focus back to its button, and give it
  // back there when they close.
  const { trigger: menuTrigger, ...afterMenu } = useOpenAfterMenu()
  const reasons = useOutdatedReasons()

  const isNote = item.kind === 'source' && item.source_type === 'manual'
  const isFile = isFileItem(item)
  const isMeeting = item.kind === 'source' && item.item_type === 'transcript'
  const trashed = Boolean(item.trashed_at)
  const source = sourceInfo(item.source_type)
  const sourceLabel = sourceName(item.source_type)
  // What the person may do comes from the item itself, by the rules the actions apply.
  const can = item.can
  const canEdit = can.edit
  // What a conversation contributes takes the level of that conversation, and the server
  // refuses any other: the level is changed on the conversation.
  const followsConversation = item.source_type === 'messaging'
  const canRelevel = can.change_level && !isPersonal && !followsConversation
  const canVerify = can.verify

  const optimistic = useOptimisticItem()
  const failed = (error: unknown) =>
    notify({ tone: 'error', title: t('detail.failed'), description: errorMessage(error) })

  // A fact or the mirror of a page as a summary: a redo asked of it, a source changed since,
  // and for a fact what it is drawn from.
  const factTarget = { kind: 'fact', id: item.id } as const
  const summaryTarget = summaryTargetOf(item)
  const summary = useSummary(summaryTarget ?? factTarget, summaryTarget !== null).data
  const summaryError = useSummaryError()
  // Verifying the fact as it is shown confirms it as a summary too: a redo asked or a
  // source changed since the person looked is refused, never cleared unseen.
  const verify = useMutation({
    mutationFn: (verified: boolean) =>
      unwrap(
        api.PUT('/api/v1/memory/items/{item_id}/verified', {
          params: { path: { item_id: item.id } },
          body: { verified, summary_revision: verified ? (summary?.revision ?? null) : null },
        }),
      ),
    onMutate: (verified) =>
      optimistic(item.id, {
        verified,
        verified_by_id: verified ? (me?.user.id ?? null) : null,
        verified_at: verified ? new Date().toISOString() : null,
      }),
    onError: (error, _, rollback) => {
      void rollback?.()
      notify({ tone: 'error', title: t('detail.failed'), description: summaryError(error) })
    },
    onSuccess: (fact) => projectActivityEdited(fact.project_id),
    onSettled: () => invalidate(),
  })
  // A person confirms the fact against its evidence as they were shown it: the flags go away.
  const confirm = useConfirmSummary(factTarget)
  const canConfirm = item.kind === 'fact' && canManage && !trashed && summary !== undefined
  const confirmButton = canConfirm ? (
    <Button
      size="sm"
      className="mt-1.5"
      loading={confirm.isPending}
      title={t('summary.confirmHelp')}
      onClick={() =>
        confirm.mutate(summary.revision, {
          onSuccess: () => notify({ title: t('summary.confirmed') }),
          onError: (error) =>
            notify({ tone: 'error', title: t('detail.failed'), description: summaryError(error) }),
          onSettled: () => invalidate(),
        })
      }
    >
      {t('summary.confirm')}
    </Button>
  ) : null
  const trash = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/memory/items/{item_id}', { params: { path: { item_id: item.id } } }),
      ),
    onMutate: async () => {
      const rollback = await optimistic(item.id, 'remove')
      onTrashed?.(item)
      return rollback
    },
    onError: (error, _, rollback) => {
      rollback?.()
      failed(error)
    },
    onSettled: () => invalidate(),
  })
  const restore = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/restore', {
          params: { path: { item_id: item.id } },
        }),
      ),
    onMutate: () => optimistic(item.id, { trashed_at: null, purge_at: null }),
    onSuccess: (restored) => {
      if (restored.kind === 'fact') projectActivityEdited(restored.project_id)
      notify({ title: t('detail.restored') })
    },
    onError: (error, _, rollback) => {
      rollback?.()
      failed(error)
    },
    onSettled: () => invalidate(),
  })

  useShortcuts(
    {
      e: () => canEdit && isNote && setEditing(true),
      l: () => canRelevel && setLeveling(true),
      v: () => canVerify && verify.mutate(!item.verified),
      o: () => item.url && window.open(item.url, '_blank', 'noopener,noreferrer'),
      Escape: () => onClose?.(),
    },
    shortcutsEnabled,
  )

  const label = itemLabel(item)
  const TitleTag = variant === 'page' ? 'h1' : 'h2'

  return (
    <MenuReturnFocus value={afterMenu.returnFocus}>
      <article aria-labelledby="memory-title" className="flex min-h-full flex-col">
        <header className={cn(variant === 'panel' ? 'px-4' : 'pt-0')}>
          <div
            className={cn(
              'flex items-center gap-1.5 text-xs text-fg-subtle',
              variant === 'panel' ? '-mr-2 h-(--topbar-height)' : 'h-9',
            )}
          >
            <span
              className={cn(
                sourceVars(item.source_type),
                'inline-flex min-w-0 items-center gap-1.5',
              )}
            >
              <ItemIcon item={item} className={iconSm} />
              <span className="truncate">
                {metaParts([typeName(item), sourceLabel, project?.name]).join(' · ')}
              </span>
            </span>
            {variant === 'panel' ? (
              <span className="ml-auto flex shrink-0 items-center">
                <Tooltip content={t('detail.openPage')}>
                  <Link
                    to={paths.memory(workspace.slug, item.id)}
                    aria-label={t('detail.openPage')}
                    className={buttonVariants({ variant: 'ghost', size: 'sm', iconOnly: true })}
                  >
                    <Maximize2 aria-hidden />
                  </Link>
                </Tooltip>
                {onClose ? (
                  <IconButton
                    label={t('detail.close')}
                    shortcut="Esc"
                    icon={<X aria-hidden />}
                    onClick={onClose}
                  />
                ) : null}
              </span>
            ) : null}
          </div>
          <TitleTag
            id="memory-title"
            className={cn(
              'font-display font-semibold tracking-heading text-balance break-words',
              variant === 'page' ? 'mt-1 text-3xl leading-tight' : 'text-xl leading-tight',
              !item.title && 'text-fg-muted',
            )}
          >
            {label || t('list.untitled')}
          </TitleTag>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            {isPersonal ? null : canRelevel && !trashed ? (
              <Tooltip content={t('detail.changeLevel')} shortcut="L">
                <button
                  type="button"
                  aria-haspopup="dialog"
                  aria-label={t('detail.changeLevel')}
                  onClick={() => setLeveling(true)}
                  className="group/level inline-flex cursor-pointer rounded-xs focus-visible:shadow-focus focus-visible:outline-none"
                >
                  <ItemLevel rank={item.level_rank} chevron />
                </button>
              </Tooltip>
            ) : (
              <ItemLevel rank={item.level_rank} />
            )}
            {followsConversation && !isPersonal ? (
              <span className="text-xs text-fg-subtle">{t('detail.followsConversation')}</span>
            ) : null}
            <TrustMark item={item} />
            {item.kind === 'fact' && item.review_status !== 'approved' ? (
              <span className="text-xs font-semibold text-warning-text">
                {t(`review.${item.review_status ?? 'pending'}`)}
              </span>
            ) : null}
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {trashed ? (
              can.restore ? (
                <Button
                  size="sm"
                  variant="primary"
                  loading={restore.isPending}
                  onClick={() => restore.mutate()}
                >
                  <RotateCcw aria-hidden />
                  {t('detail.restore')}
                </Button>
              ) : null
            ) : (
              <>
                {canEdit && isNote ? (
                  <Tooltip content={t('detail.edit')} shortcut="E">
                    <Button size="sm" onClick={() => setEditing(true)}>
                      <Pencil aria-hidden />
                      {t('detail.edit')}
                    </Button>
                  </Tooltip>
                ) : null}
                {canVerify ? (
                  <Tooltip
                    content={item.verified ? t('detail.unverify') : t('detail.verify')}
                    shortcut="V"
                  >
                    <Button
                      size="sm"
                      variant={item.verified ? 'secondary' : 'primary'}
                      onClick={() => verify.mutate(!item.verified)}
                    >
                      <BadgeCheck aria-hidden />
                      {item.verified ? t('detail.unverify') : t('detail.verify')}
                    </Button>
                  </Tooltip>
                ) : null}
                <OpenConversationButton item={item} />
                {item.url ? (
                  <Tooltip content={t('detail.openSourceHint')} shortcut="O">
                    <Button asChild size="sm" variant="ghost">
                      <a href={item.url} target="_blank" rel="noopener noreferrer nofollow">
                        {source.brand
                          ? t('detail.openIn', { source: source.brand })
                          : t('detail.openSource')}
                        <ArrowUpRight aria-hidden />
                      </a>
                    </Button>
                  </Tooltip>
                ) : null}
                <DropdownMenu>
                  <DropdownMenuTrigger asChild ref={menuTrigger}>
                    <IconButton label={t('detail.more')} icon={<Ellipsis aria-hidden />} />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" onCloseAutoFocus={afterMenu.onCloseAutoFocus}>
                    {item.kind === 'page' && item.external_id ? (
                      <ShowInGraphItem type="page" id={item.external_id} />
                    ) : (
                      <ShowInGraphItem type="item" id={item.id} />
                    )}
                    <DropdownMenuItem
                      icon={<Flag aria-hidden />}
                      onSelect={() => afterMenu.later(() => setReporting(true))}
                    >
                      {t('detail.report')}
                    </DropdownMenuItem>
                    {item.kind === 'fact' && canManage ? (
                      <DropdownMenuItem
                        icon={<RotateCw aria-hidden />}
                        onSelect={() => afterMenu.later(() => setAskingRedo(true))}
                      >
                        {t('summary.askRedo')}
                      </DropdownMenuItem>
                    ) : null}
                    {can.trash ? (
                      <>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                          danger
                          icon={<Trash2 aria-hidden />}
                          onSelect={() => trash.mutate()}
                        >
                          {t('detail.trash')}
                        </DropdownMenuItem>
                      </>
                    ) : null}
                  </DropdownMenuContent>
                </DropdownMenu>
              </>
            )}
          </div>
        </header>

        {/* One column as wide as the panel: a long line scrolls or wraps inside it. */}
        <div
          className={cn(
            'grid grid-cols-[minmax(0,1fr)] gap-5 pb-8',
            variant === 'panel' ? 'px-4 pt-4' : 'pt-6',
          )}
        >
          {trashed && item.purge_at ? (
            <Notice icon={<Trash2 aria-hidden />}>
              {t('detail.inTrash', { date: formatDate(item.purge_at, i18n.language) })}
            </Notice>
          ) : null}
          {item.kind === 'fact' && item.review_status === 'pending' && canManage ? (
            <Notice icon={<Inbox aria-hidden />}>
              {t('detail.pending')}{' '}
              <Link
                to={paths.review(workspace.slug)}
                className="font-semibold text-secondary-text hover:underline"
              >
                {t('detail.goReview')}
              </Link>
            </Notice>
          ) : null}
          {item.kind === 'fact' && !trashed ? <FactContradictions itemId={item.id} /> : null}
          {summary?.needs_redo && !trashed ? (
            <Notice warning icon={<History aria-hidden />}>
              {reasons({
                needs_redo: true,
                redo_requested_by_agent: summary.redo_requested_by_agent,
              })}
              {summary.redo_note ? (
                <span className="mt-1 block border-l-2 border-current pl-2 break-words">
                  {summary.redo_note}
                </span>
              ) : null}
              {confirmButton ? <span className="block">{confirmButton}</span> : null}
            </Notice>
          ) : null}
          {item.evidence_lost ? (
            <Notice warning icon={<TriangleAlert aria-hidden />}>
              {t('detail.evidenceLost')}
            </Notice>
          ) : item.kind === 'page' ? (
            summary?.possibly_stale && !trashed ? (
              <Notice warning icon={<History aria-hidden />}>
                {reasons({ possibly_stale: true })}
              </Notice>
            ) : null
          ) : item.evidence_changed || summary?.possibly_stale ? (
            <Notice warning icon={<TriangleAlert aria-hidden />}>
              {t('detail.evidenceChanged')}
              {confirmButton && !summary?.needs_redo ? (
                <span className="block">{confirmButton}</span>
              ) : null}
            </Notice>
          ) : null}

          {isFile ? <FileBlock itemId={item.id} canManage={can.edit} /> : null}

          <ItemResults workspace={workspace} item={item} />
          {isCalendarEvent(item) && !trashed ? (
            <MeetingPrep itemId={item.id} hrefFor={hrefFor} />
          ) : null}
          {item.body.trim() ? (
            <>
              {isFile ? (
                <h3 className="-mb-3 text-xs font-semibold text-fg-subtle">
                  {tFiles('detail.text')}
                </h3>
              ) : null}
              {/* The memory's own words are read on paper, even inside the glass panel. */}
              <div className={cn(variant === 'panel' && 'paper rounded-lg px-4 py-3')}>
                {isMeeting && !trashed ? (
                  <MeetingBody item={item} />
                ) : item.body_format === 'markdown' ? (
                  <Markdown>{item.body}</Markdown>
                ) : (
                  <p className="text-md leading-relaxed break-words whitespace-pre-wrap">
                    {item.body}
                  </p>
                )}
              </div>
            </>
          ) : isFile ? null : (
            <p className="text-fg-subtle">{t('detail.noText')}</p>
          )}

          <Provenance item={item} />
          {isPersonal ? null : (
            <WhoCanRead item={item} canSeeAudience={can.change_level} projectName={project?.name} />
          )}
          {item.kind === 'fact' ? (
            <Section
              title={t('detail.evidence')}
              action={
                canManage && !trashed ? (
                  <button
                    type="button"
                    onClick={() => setEditingSources(true)}
                    aria-label={t('summary.sources.factEdit')}
                    title={t('summary.sources.factEdit')}
                    className="grid size-(--control-xs) cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    <Pencil aria-hidden className={iconXs} />
                  </button>
                ) : null
              }
            >
              <RelatedList items={item.evidence} hrefFor={hrefFor} empty={t('detail.noEvidence')} />
            </Section>
          ) : item.kind !== 'page' ? (
            <Section title={t('detail.facts')}>
              <RelatedList items={item.facts} hrefFor={hrefFor} empty={t('detail.noFacts')} />
            </Section>
          ) : null}
          {item.kind === 'fact' && item.review_status !== 'approved' ? null : (
            <Backlinks itemId={item.id} />
          )}
          <p className="text-xs text-fg-subtle">
            {t('detail.added', {
              date: formatDateTime(item.created_at, i18n.language),
            })}
            {item.updated_at !== item.created_at
              ? ` · ${t('detail.changed', { time: formatRelative(item.updated_at, i18n.language) })}`
              : ''}
          </p>
        </div>

        {isNote ? <NoteDialog open={editing} onOpenChange={setEditing} note={item} /> : null}
        <LevelDialog item={item} open={leveling} onOpenChange={setLeveling} />
        <ReportDialog itemId={item.id} open={reporting} onOpenChange={setReporting} />
        {item.kind === 'fact' && canManage ? (
          <SourcesDialog
            target={factTarget}
            workspaceId={item.workspace_id}
            summary={summary}
            open={editingSources}
            onOpenChange={setEditingSources}
          />
        ) : null}
        {item.kind === 'fact' && canManage ? (
          <RedoDialog
            target={{ kind: 'fact', id: item.id }}
            open={askingRedo}
            onOpenChange={setAskingRedo}
          />
        ) : null}
      </article>
    </MenuReturnFocus>
  )
}

function Notice({
  icon,
  warning = false,
  children,
}: {
  icon: ReactNode
  warning?: boolean
  children: ReactNode
}) {
  return (
    <p
      className={cn(
        'flex items-start gap-2 rounded-md px-3 py-2 text-sm leading-snug',
        warning ? 'bg-warning-soft text-warning-text' : 'bg-glass-hover text-fg-muted',
        '[&>svg]:mt-px [&>svg]:shrink-0',
      )}
    >
      {icon}
      <span>{children}</span>
    </p>
  )
}

/** Where the item comes from, said in a sentence, with who verified it. */
function Provenance({ item }: { item: Detail }) {
  const { t, i18n } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const names = usePeopleNames(workspace)
  const me = useMe().data
  const sourceName = useSourceName()
  const kind = provenanceKind(item)
  const ago = formatRelative(item.created_at, i18n.language)
  const nameOf = (userId: string | null | undefined) =>
    userId ? (userId === me?.user.id ? t('detail.you') : names.get(userId)) : undefined
  const writer = nameOf(item.provenance.user_id) ?? item.author?.name ?? undefined
  const client = item.provenance.client_name

  let sentence: string
  switch (kind) {
    case 'imported':
      sentence = t('provenance.imported', { source: sourceName(item.source_type), time: ago })
      break
    case 'uploaded':
      sentence = writer
        ? t('provenance.uploadedBy', { name: writer, time: ago })
        : t('provenance.uploaded', { time: ago })
      break
    case 'written':
      sentence = writer
        ? t('provenance.writtenBy', { name: writer, time: ago })
        : t('provenance.written', { time: ago })
      break
    case 'extracted':
      sentence = t('provenance.extracted', { time: ago })
      break
    case 'mirrored':
      sentence = t('provenance.mirrored')
      break
    case 'agent':
      sentence = client
        ? t('provenance.agentNamed', { client, time: ago })
        : t('provenance.agent', { time: ago })
      break
    case 'automation':
      sentence = t('provenance.automation', { time: ago })
      break
    default:
      sentence = client
        ? t('provenance.ingestedBy', { client, time: ago })
        : writer
          ? t('provenance.ingestedPerson', { name: writer, time: ago })
          : t('provenance.ingested', { time: ago })
  }
  const verifier = nameOf(item.verified_by_id)

  return (
    <Section title={t('detail.from')}>
      <p>{sentence}</p>
      {kind === 'imported' && item.author?.name ? (
        <p className="mt-1 text-fg-muted">
          {t('provenance.author', { name: item.author.name, source: sourceName(item.source_type) })}
          {item.source_updated_at
            ? ` · ${t('provenance.updatedThere', { time: formatRelative(item.source_updated_at, i18n.language) })}`
            : ''}
        </p>
      ) : null}
      {item.kind === 'fact' && item.verified && item.verified_at ? (
        <p className="mt-1 flex items-center gap-1.5 text-secondary-text">
          <BadgeCheck aria-hidden className={iconSm} />
          {verifier
            ? t('provenance.verifiedBy', {
                name: verifier,
                date: formatDate(item.verified_at, i18n.language),
              })
            : t('provenance.verifiedOn', { date: formatDate(item.verified_at, i18n.language) })}
        </p>
      ) : item.kind === 'fact' && item.origin === 'auto' ? (
        <p className="mt-1 text-fg-muted">{t('provenance.notVerified')}</p>
      ) : null}
    </Section>
  )
}

/** The level in words and, for editors, how many people that is. */
function WhoCanRead({
  item,
  canSeeAudience,
  projectName,
}: {
  item: Detail
  canSeeAudience: boolean
  projectName?: string
}) {
  const { t } = useTranslation('memories')
  const audience = useAudience(item.id, item.level_rank, canSeeAudience)
  return (
    <Section title={t('detail.whoCanRead')}>
      <div className="flex flex-wrap items-center gap-2">
        <ItemLevel rank={item.level_rank} />
        <span className="text-fg-muted">
          {item.audience_id
            ? t('audience.private')
            : t('audience.project', { project: projectName ?? '' })}
        </span>
      </div>
      {audience.data ? (
        <p className="mt-1.5 flex items-center gap-1.5 text-fg-muted">
          {t('audience.count', { count: audience.data.before })}
        </p>
      ) : null}
    </Section>
  )
}

/** Related items; what the reader cannot open is one placeholder, with no title or count. */
export function RelatedList({
  items,
  hrefFor,
  empty,
}: {
  items: RelatedItem[]
  hrefFor: (itemId: string) => string
  empty: string
}) {
  const { t } = useTranslation('memories')
  if (!items.length) return <p className="text-fg-subtle">{empty}</p>
  return (
    <ul className="grid gap-1.5">
      {items.map((related, index) => (
        <li key={related.id ?? `${related.state}-${index}`}>
          {related.state === 'available' && related.id ? (
            <Link
              to={hrefFor(related.id)}
              className="block rounded-md border border-glass-divider bg-glass-control px-3 py-2 transition-colors duration-(--duration-fast) ease-out hover:border-border-strong hover:bg-glass-selected"
            >
              <span className="flex items-center gap-2">
                <ItemIcon item={related} className={cn(iconSm, 'shrink-0')} />
                <span className="min-w-0 flex-1 truncate font-medium">
                  {itemLabel(related) || t('list.untitled')}
                </span>
                <TrustMark item={related} compact />
              </span>
              {related.title && related.excerpt ? (
                <span className="mt-0.5 line-clamp-2 text-xs text-fg-muted">
                  {plainText(related.excerpt)}
                </span>
              ) : null}
              {related.changed ? (
                <span className="mt-1 flex items-center gap-1 text-xs font-medium text-warning-text">
                  <TriangleAlert aria-hidden className="size-3" />
                  {t('detail.changedSince')}
                </span>
              ) : null}
            </Link>
          ) : (
            <span className="flex items-center gap-2 rounded-md border border-dashed border-border-strong px-3 py-2 text-fg-subtle">
              {related.state === 'restricted' ? (
                <ShieldOff aria-hidden className={iconSm} />
              ) : (
                <Trash2 aria-hidden className={iconSm} />
              )}
              {related.state === 'restricted' ? t('detail.restricted') : t('detail.removed')}
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

/** The pages that cite this item, among the ones the reader can open. */
function Backlinks({ itemId }: { itemId: string }) {
  const { t } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const backlinks = useBacklinks(itemId)
  return (
    <Section title={t('detail.citedIn')}>
      <BacklinkList workspace={workspace} backlinks={backlinks} empty={t('detail.noBacklinks')} />
    </Section>
  )
}
