import { createReactBlockSpec } from '@blocknote/react'
import {
  ArrowUpRight,
  FileText,
  History,
  Link2,
  Lock,
  Minus,
  Pencil,
  RefreshCw,
  TriangleAlert,
  Unlink,
} from 'lucide-react'
import { useContext, useEffect, useId, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { isApiError } from '@/api/client'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Input, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { failureOf, useHost, useNear } from '@/features/embeds/parts'
import type { PageEditor } from '@/features/pages/editor/schema'
import i18n from '@/i18n'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useSyncedBlock, useSyncedBlocksEnabled, useUpdateSyncedBlock, visitOf } from './api'
import type { SyncedBlock } from './api'
import { splitLine } from './content'
import { SyncedBlockPreview } from './preview'
import { SyncedDialogs, VersionsDialog } from './SyncedDialogs'
import { forSession, useSyncedUi } from './state'
import type { Draft, SyncedPlace } from './state'

/*
 * A synced block in a page (backend: syna.synced_blocks): the block keeps only the id. Its
 * content is read for each reader from the original page; a reader who cannot read the
 * original sees that it is not available, never its title, its page or how many show it.
 */
export const syncedBlockSpec = createReactBlockSpec(
  {
    type: 'syncedBlock',
    propSchema: { syncedBlockId: { default: '' } },
    content: 'none',
  },
  {
    meta: { selectable: false },
    render: ({ block, editor }) => (
      <SyncedBlockSlot
        blockId={block.id}
        id={block.props.syncedBlockId}
        editor={editor as unknown as PageEditor}
      />
    ),
    // Copied out of the page, it carries nothing of the content.
    toExternalHTML: () => <p>{i18n.t('label', { ns: 'syncedBlocks' })}</p>,
  },
)

/** The block as the page shows it: a reference only, asking nothing, while the instance
 * keeps synced blocks off and in a past version of the page (`SyncedBlockPreview`). There,
 * a reader of the original can open its history, which the server answers only to them. */
export function SyncedBlockSlot(props: { blockId: string; id: string; editor: PageEditor }) {
  const { t } = useTranslation('syncedBlocks')
  const enabled = useSyncedBlocksEnabled()
  const preview = useContext(SyncedBlockPreview)
  const [history, setHistory] = useState(false)
  if (!enabled || preview) {
    return (
      <div data-synced-block="" className="my-2 w-full" contentEditable={false}>
        <SyncedNote
          role="note"
          icon={<RefreshCw aria-hidden />}
          title={t('label')}
          body={t(enabled ? 'inert.preview' : 'inert.disabled')}
          action={
            enabled && props.id ? (
              <Button size="sm" onClick={() => setHistory(true)}>
                <History aria-hidden />
                {t('menu.versions')}
              </Button>
            ) : undefined
          }
        />
        {history ? (
          <VersionsDialog id={props.id} canEdit={false} onClose={() => setHistory(false)} />
        ) : null}
      </div>
    )
  }
  return <SyncedBlockView {...props} />
}

export function SyncedContent({ title, lines }: Pick<SyncedBlock, 'title' | 'lines'>) {
  const { t } = useTranslation('syncedBlocks')
  if (!title && lines.length === 0) return <p className="m-0 text-fg-subtle">{t('empty')}</p>
  return (
    <div className="grid gap-1">
      {title ? <p className="m-0 font-semibold text-fg">{title}</p> : null}
      {lines.length ? (
        <ul className="m-0 list-disc pl-6">
          {lines.map((line, index) => {
            const [label, rest] = splitLine(line)
            return (
              <li key={index} className="py-0.5">
                {label ? <b className="font-semibold">{label}</b> : null}
                {rest}
              </li>
            )
          })}
        </ul>
      ) : null}
    </div>
  )
}

/** The quiet frame for what is not the content itself. */
export function SyncedNote({
  icon,
  title,
  body,
  action,
  role,
}: {
  icon: React.ReactNode
  title: string
  body: string
  action?: React.ReactNode
  role?: 'note' | 'alert'
}) {
  return (
    <div
      role={role}
      className="flex items-start gap-2 rounded-md border border-border bg-subtle p-3 text-sm leading-snug text-fg-muted [&>svg]:mt-0.5 [&>svg]:size-3.5 [&>svg]:shrink-0"
    >
      {icon}
      <div className="grid gap-0.5">
        <b className="font-semibold text-fg">{title}</b>
        <span>{body}</span>
        {action ? <div className="mt-2">{action}</div> : null}
      </div>
    </div>
  )
}

/** The address of a synced block where a page shows it: `/pages/<page>#synced-<block of the
 * page>`. The block of the page, not the synced block: a page may show one twice. */
export function syncedAnchor(containerId: string): string {
  return `synced-${containerId}`
}

// The navigations already brought to their block: a block drawn again does not scroll again.
const reached = new Set<string>()

/** Brings a block of the page into view when the address of the page names it. */
function useReachedFromLink(id: string) {
  const location = useLocation()
  useEffect(() => {
    const anchor = syncedAnchor(id)
    const visit = `${location.key} ${anchor}`
    if (!id || location.hash !== `#${anchor}` || reached.has(visit)) return
    reached.add(visit)
    document.getElementById(anchor)?.scrollIntoView({ block: 'center' })
  }, [id, location.hash, location.key])
}

export function SyncedBlockView({
  blockId,
  id,
  editor,
}: {
  blockId: string
  id: string
  editor: PageEditor
}) {
  const { t } = useTranslation('syncedBlocks')
  const [ref, near] = useNear<HTMLDivElement>()
  const host = useHost()
  const synced = useSyncedBlock(id, visitOf(editor), near)
  const pageId = host.references?.pageId ?? ''
  const session = useMe().data?.user.id ?? ''
  const place: SyncedPlace = { session, hostId: pageId, containerId: blockId, blockId: id }
  const [ui, setUi] = useSyncedUi(place)
  useEffect(() => forSession(session), [session])
  useReachedFromLink(blockId)

  let body: React.ReactNode
  if (!id || failureOf(synced.error) === 'hidden') {
    body = (
      <SyncedNote
        role="note"
        icon={<Lock aria-hidden />}
        title={t('unavailable.title')}
        body={t('unavailable.body')}
      />
    )
  } else if (synced.isError) {
    body = (
      <SyncedNote
        role="alert"
        icon={<TriangleAlert aria-hidden />}
        title={t('failed.title')}
        body={t('failed.body')}
        action={
          <Button size="sm" onClick={() => void synced.refetch()}>
            {t('failed.retry')}
          </Button>
        }
      />
    )
  } else if (!synced.data || !synced.isAuthorized) {
    body = (
      <div
        role="status"
        aria-busy="true"
        className="grid gap-2 rounded-md border border-border p-3"
      >
        <span className="sr-only">{t('loading')}</span>
        <Skeleton className="h-4 w-1/3" />
        <Skeleton className="h-4 w-2/3" />
      </div>
    )
  }
  if (body) {
    return (
      <div
        ref={ref}
        id={syncedAnchor(blockId)}
        data-synced-block=""
        className="my-2 w-full"
        contentEditable={false}
      >
        {body}
      </div>
    )
  }

  const block = synced.data!
  const original = block.source.page_id === pageId
  const editing = ui.draft !== null && block.can_edit
  return (
    <section
      ref={ref}
      id={syncedAnchor(blockId)}
      data-synced-block=""
      aria-label={t('label')}
      contentEditable={false}
      className={cn(
        'group/synced relative -mx-3 mt-5 mb-1 w-[calc(100%+1.5rem)] rounded-md border border-transparent p-3 transition-colors duration-(--duration-fast)',
        'hover:border-border-strong focus-within:border-border-strong',
        editing && 'border-secondary hover:border-secondary focus-within:border-secondary',
      )}
    >
      <div
        className={cn(
          'absolute -top-3.5 left-2 z-1 flex min-h-6.5 max-w-[calc(100%-1rem)] items-center gap-1 rounded-sm border border-transparent px-1 text-xs text-fg-muted',
          'group-hover/synced:border-border-strong group-hover/synced:bg-surface group-focus-within/synced:border-border-strong group-focus-within/synced:bg-surface pointer-coarse:border-border pointer-coarse:bg-surface',
          editing && 'border-secondary bg-surface text-secondary-text',
        )}
      >
        <SyncedMenu
          block={block}
          place={place}
          pageId={pageId}
          original={original}
          canEditPage={host.canEditPage && editor.isEditable}
          onEdit={() =>
            setUi({
              draft: {
                title: block.title,
                lines: block.lines.join('\n'),
                baseVersion: block.version,
              },
            })
          }
        />
        <span
          className={cn(
            'hidden min-w-0 items-center gap-1 whitespace-nowrap group-hover/synced:flex group-focus-within/synced:flex pointer-coarse:flex',
            editing && 'flex',
          )}
        >
          <b className="font-semibold">
            {editing ? t('editingOriginal') : original ? t('original') : t('synced')}
          </b>
          {!original && !editing ? (
            <>
              <span aria-hidden>·</span>
              <OriginalLink block={block} />
            </>
          ) : null}
        </span>
      </div>
      {editing ? (
        <SyncedForm
          block={block}
          draft={ui.draft!}
          onChange={(change) => setUi({ draft: { ...ui.draft!, ...change } })}
          onDone={() => setUi({ draft: null })}
        />
      ) : (
        <SyncedContent title={block.title} lines={block.lines} />
      )}
      <SyncedDialogs block={block} place={place} editor={editor} />
    </section>
  )
}

function OriginalLink({ block }: { block: SyncedBlock }) {
  const navigate = useNavigate()
  return (
    <button
      type="button"
      onClick={() => void navigate(`/pages/${block.source.page_id}`)}
      className="max-w-44 cursor-pointer truncate underline underline-offset-2 hover:text-fg"
    >
      {block.source.title || i18n.t('untitled', { ns: 'pages' })}
    </button>
  )
}

function SyncedMenu({
  block,
  place: shown,
  pageId,
  original,
  canEditPage,
  onEdit,
}: {
  block: SyncedBlock
  place: SyncedPlace
  pageId: string
  original: boolean
  canEditPage: boolean
  onEdit: () => void
}) {
  const { t } = useTranslation('syncedBlocks')
  const { t: tPages } = useTranslation('pages')
  const navigate = useNavigate()
  const notify = useToast()
  const [, setUi] = useSyncedUi(shown)
  const untitled = (title: string) => title || tPages('untitled')
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={t('options')}
          title={t('options')}
          className="grid size-6 cursor-pointer place-items-center rounded-sm text-fg-subtle hover:bg-glass-hover hover:text-fg focus-visible:shadow-focus focus-visible:outline-none data-[state=open]:bg-glass-active"
        >
          <RefreshCw aria-hidden className="size-3.5" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        {block.can_edit ? (
          <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={onEdit}>
            {t('menu.edit')}
          </DropdownMenuItem>
        ) : (
          <DropdownMenuLabel>{t('menu.readOnly')}</DropdownMenuLabel>
        )}
        {!original ? (
          <DropdownMenuItem
            icon={<ArrowUpRight aria-hidden />}
            end={<span className="block max-w-24 truncate">{untitled(block.source.title)}</span>}
            onSelect={() => void navigate(`/pages/${block.source.page_id}`)}
          >
            {t('menu.goToOriginal')}
          </DropdownMenuItem>
        ) : null}
        {pageId ? (
          <DropdownMenuItem
            icon={<Link2 aria-hidden />}
            onSelect={() =>
              void navigator.clipboard
                ?.writeText(
                  `${window.location.origin}/pages/${pageId}#${syncedAnchor(shown.containerId)}`,
                )
                .then(() => notify({ tone: 'success', title: t('menu.copied') }))
            }
          >
            {t('menu.copyLink')}
          </DropdownMenuItem>
        ) : null}
        <DropdownMenuItem
          icon={<History aria-hidden />}
          onSelect={() => setUi({ dialog: 'versions' })}
        >
          {t('menu.versions')}
        </DropdownMenuItem>
        {block.shown_in.length ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>{t('menu.shownIn')}</DropdownMenuLabel>
            {block.shown_in.map((place) => (
              <DropdownMenuItem
                key={place.page_id}
                icon={<FileText aria-hidden />}
                end={place.page_id === pageId ? t('menu.thisPage') : undefined}
                onSelect={() =>
                  place.page_id === pageId ? undefined : void navigate(`/pages/${place.page_id}`)
                }
              >
                {untitled(place.title)}
              </DropdownMenuItem>
            ))}
          </>
        ) : null}
        {!original && canEditPage ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>{t('menu.inThisPage')}</DropdownMenuLabel>
            <DropdownMenuItem
              icon={<Unlink aria-hidden />}
              onSelect={() => setUi({ dialog: 'detach' })}
            >
              {t('menu.detach')}
            </DropdownMenuItem>
            <DropdownMenuItem
              icon={<Minus aria-hidden />}
              onSelect={() => setUi({ dialog: 'remove' })}
            >
              {t('menu.remove')}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function SyncedForm({
  block,
  draft,
  onChange,
  onDone,
}: {
  block: SyncedBlock
  draft: Draft
  onChange: (change: Partial<Draft>) => void
  onDone: () => void
}) {
  const { t } = useTranslation('syncedBlocks')
  const hint = useId()
  const save = useUpdateSyncedBlock(block.id)
  const failure = save.error
    ? isApiError(save.error, 409)
      ? save.error.code === 'page.locked'
        ? t('form.locked')
        : t('form.conflict')
      : isApiError(save.error, 403) || isApiError(save.error, 404)
        ? t('form.denied')
        : t('form.failed')
    : null

  const submit = (event: FormEvent) => {
    event.preventDefault()
    save.mutate(
      { title: draft.title, lines: draft.lines.split('\n'), base_version: draft.baseVersion },
      { onSuccess: onDone },
    )
  }
  return (
    <form className="grid gap-3 pt-2" onSubmit={submit} data-synced-form="">
      <div className="flex items-start gap-2 text-sm text-fg-muted">
        <RefreshCw aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        <span>{t('form.hint')}</span>
      </div>
      <label className="grid gap-1 text-sm font-semibold text-fg">
        {t('form.title')}
        <Input
          autoFocus
          value={draft.title}
          maxLength={200}
          onChange={(event) => onChange({ title: event.target.value })}
          autoComplete="off"
        />
      </label>
      <label className="grid gap-1 text-sm font-semibold text-fg">
        {t('form.lines')}
        <Textarea
          rows={3}
          value={draft.lines}
          aria-describedby={hint}
          className="min-h-14 font-normal"
          onChange={(event) => onChange({ lines: event.target.value })}
        />
      </label>
      <div id={hint} className="text-sm text-fg-muted">
        {t('form.linesHint')}
      </div>
      {failure ? (
        <div role="alert" className="text-sm text-danger-text">
          {failure}
        </div>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>
          {t('form.cancel')}
        </Button>
        <Button type="submit" variant="primary" loading={save.isPending}>
          {failure && failure !== t('form.conflict') ? t('form.retry') : t('form.save')}
        </Button>
      </div>
    </form>
  )
}
