import {
  AtSign,
  CircleSlash,
  Clock,
  ExternalLink,
  FileText,
  Files,
  Globe,
  Lightbulb,
  Link2,
  Paperclip,
  Share2,
  Table2,
} from 'lucide-react'
import type { TFunction } from 'i18next'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { hasCapability, useInstance, useLevels, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { Input, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { PeopleWithAccess } from '@/features/grants/PeopleWithAccess'
import { usePage, usePageChildren } from '@/features/pages/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, timeAgo } from '@/features/pages/time'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  previewScope,
  scopeMissing,
  stalePreview,
  usePublicLink,
  usePublicLinkPreview,
  useCreatePublicLink,
  useRevokePublicLink,
  useUpdatePublicLink,
} from './api'
import type { LinkChange, PublicLinkInfo, PublicLinkPreview, PublicLinkState } from './api'
import { EXPIRY_CHOICES, expiryChoiceOf, expiryFrom } from './expiry'
import type { ExpiryChoice } from './expiry'

interface SharedPage {
  id: string
  title: string
  level_rank: number
  kind: string
}

const tabPanel = 'min-h-0 flex-col pt-0 data-[state=active]:flex'

/** "Share" in the top bar of a page: who can see it and why, and its public link. */
export function ShareControl({ workspace, page }: { workspace: Workspace; page: SharedPage }) {
  const { t } = useTranslation('sharing')
  const state = usePublicLink(page.id)
  const [open, setOpen] = useState(false)
  const published = state.data?.published ?? false
  // A database goes on the web with the page it is in.
  const web = page.kind !== 'database' || published
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        size="sm"
        variant={published ? 'ghost' : 'secondary'}
        aria-haspopup="dialog"
        onClick={() => {
          setOpen(true)
          // What waits for a review, or a pause, may have changed since the page opened.
          void state.refetch()
        }}
        className={cn('max-sm:px-2', published && 'text-secondary-text')}
      >
        {/* On a phone it is an icon: the title needs the room. */}
        {published ? <Globe aria-hidden className={iconSm} /> : null}
        {published ? null : <Share2 aria-hidden className={cn(iconSm, 'sm:hidden')} />}
        <span className="max-sm:sr-only">{published ? t('button.public') : t('button.share')}</span>
      </Button>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col">
        <DialogHeader title={t('dialog.title')} />
        <Tabs defaultValue={published ? 'web' : 'people'} className="flex min-h-0 flex-1 flex-col">
          <TabsList className="shrink-0 px-5">
            <TabsTrigger value="people">{t('dialog.people')}</TabsTrigger>
            {web ? <TabsTrigger value="web">{t('dialog.web')}</TabsTrigger> : null}
          </TabsList>
          <TabsContent value="people" className={tabPanel}>
            <PeopleWithAccess page={page} onClose={() => setOpen(false)} />
          </TabsContent>
          <TabsContent value="web" className={tabPanel}>
            {open ? (
              state.isPending ? (
                <DialogBody aria-busy>
                  <span className="sr-only">{t('dialog.loading')}</span>
                  <Skeleton className="w-3/4" />
                  <Skeleton className="h-24 w-full" />
                </DialogBody>
              ) : state.isError ? (
                <DialogBody>
                  <FormAlert>{errorMessage(state.error)}</FormAlert>
                </DialogBody>
              ) : (
                <ShareBody
                  workspace={workspace}
                  page={page}
                  state={state.data}
                  onClose={() => setOpen(false)}
                />
              )
            ) : null}
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}

function ShareBody({
  workspace,
  page,
  state,
  onClose,
}: {
  workspace: Workspace
  page: SharedPage
  state: PublicLinkState
  onClose: () => void
}) {
  if (state.link && state.can_manage) {
    return <ManageLink workspace={workspace} page={page} link={state.link} onClose={onClose} />
  }
  if (state.published && state.published_via_page_id && state.published_via_page_id !== page.id) {
    return <PublishedAbove workspace={workspace} viaPageId={state.published_via_page_id} />
  }
  if (state.published) return <PublishedForReader />
  if (state.can_manage) return <CreateLink workspace={workspace} page={page} onClose={onClose} />
  return <CannotShare workspace={workspace} page={page} />
}

// --- Publishing -------------------------------------------------------------

function CreateLink({
  workspace,
  page,
  onClose,
}: {
  workspace: Workspace
  page: SharedPage
  onClose: () => void
}) {
  const { t } = useTranslation('sharing')
  const notify = useToast()
  const [includeSubpages, setIncludeSubpages] = useState(false)
  const [expiry, setExpiry] = useState<ExpiryChoice>('never')
  const [date, setDate] = useState('')
  const preview = usePublicLinkPreview(page.id, { includeSubpages })
  const create = useCreatePublicLink(page.id)
  const expiresAt = expiryFrom(expiry, date)
  const dateMissing = expiry === 'date' && !expiresAt

  function publish() {
    if (!preview.data) return
    create.mutate(
      {
        include_subpages: includeSubpages,
        expires_at: expiresAt ?? null,
        // Exactly what the preview showed: nothing added since is published.
        ...previewScope(preview.data),
      },
      {
        onSuccess: (state) => {
          if (state.link?.url) void navigator.clipboard?.writeText(state.link.url).catch(() => {})
          notify({ title: t('create.done'), description: t('create.doneBody') })
        },
      },
    )
  }

  return (
    <>
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription>{t('create.lead')}</DialogDescription>
        <LinkOptions
          includeSubpages={includeSubpages}
          onIncludeSubpages={setIncludeSubpages}
          expiry={expiry}
          onExpiry={setExpiry}
          date={date}
          onDate={setDate}
        />
        <Exposure
          workspace={workspace}
          pageId={page.id}
          preview={preview.data}
          loading={preview.isPending || preview.isPlaceholderData}
          error={preview.error}
          expiresAt={expiresAt}
        />
        <ConfirmFailure error={create.error} />
      </DialogBody>
      <DialogFooter>
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button
          variant="primary"
          loading={create.isPending}
          disabled={!preview.data || preview.isPlaceholderData || dateMissing}
          onClick={publish}
        >
          <Globe aria-hidden className={iconSm} />
          {t('create.submit')}
        </Button>
      </DialogFooter>
    </>
  )
}

/**
 * Why a confirmation did not go through. When what would be public changed meanwhile the list
 * above already shows the fresh version: the person reads it and confirms again.
 */
function ConfirmFailure({ error }: { error: unknown }) {
  const { t } = useTranslation('sharing')
  if (!error) return null
  if (stalePreview(error) || scopeMissing(error)) {
    return (
      <Callout tone="warning" label={t('stale.label')}>
        {t('stale.body')}
      </Callout>
    )
  }
  return <FormAlert>{errorMessage(error)}</FormAlert>
}

function LinkOptions({
  includeSubpages,
  onIncludeSubpages,
  expiry,
  onExpiry,
  date,
  onDate,
}: {
  includeSubpages: boolean
  onIncludeSubpages: (value: boolean) => void
  expiry: ExpiryChoice
  onExpiry: (value: ExpiryChoice) => void
  date: string
  onDate: (value: string) => void
}) {
  const { t } = useTranslation('sharing')
  const today = new Date()
  const min = new Date(today.getTime() - today.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 10)
  return (
    <div className="grid gap-3">
      <Switch
        checked={includeSubpages}
        onCheckedChange={onIncludeSubpages}
        label={
          <span className="grid leading-snug">
            <span className="font-medium text-fg">{t('options.subpages')}</span>
            <span className="text-sm text-fg-subtle">{t('options.subpagesHelp')}</span>
          </span>
        }
        className="items-start [&>button]:mt-0.5"
      />
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="share-expiry" className="text-sm font-medium text-fg">
          {t('options.expiry')}
        </label>
        <Select
          id="share-expiry"
          value={expiry}
          onChange={(event) => onExpiry(event.target.value as ExpiryChoice)}
          className="w-auto"
        >
          {EXPIRY_CHOICES.map((choice) => (
            <option key={choice} value={choice}>
              {t(`options.expiries.${choice}`)}
            </option>
          ))}
        </Select>
        {expiry === 'date' ? (
          <Input
            type="date"
            aria-label={t('options.date')}
            min={min}
            value={date}
            onChange={(event) => onDate(event.target.value)}
            className="w-auto"
          />
        ) : null}
      </div>
    </div>
  )
}

/** Exactly what becomes public, said so that the consequence cannot be missed. */
function Exposure({
  workspace,
  pageId,
  preview,
  loading,
  error,
  expiresAt,
  heading,
}: {
  workspace: Workspace
  pageId: string
  preview: PublicLinkPreview | undefined
  loading: boolean
  error: unknown
  expiresAt?: string | null
  heading?: string
}) {
  const { t, i18n } = useTranslation('sharing')
  const levels = useLevels(workspace.id)
  // A database kept inside the page is one of its sub-pages: with them, it is published.
  const children = usePageChildren(
    preview?.project_id ?? '',
    pageId,
    Boolean(preview?.include_subpages),
  )
  const published = new Set(preview?.page_ids ?? [])
  const inlineDatabases = preview?.include_subpages
    ? (children.data ?? []).filter(
        (node) => node.node === 'page' && node.kind === 'database' && published.has(node.id),
      ).length
    : 0
  if (error) return <FormAlert>{errorMessage(error)}</FormAlert>
  const level = levels.data?.find((item) => item.rank === preview?.level_rank)
  const hidden: { icon: ReactNode; text: string }[] = []
  const leftOut: { icon: ReactNode; text: string }[] = []
  if (preview?.embedded_whiteboards) {
    leftOut.push({
      icon: <BoardIcon className={iconSm} />,
      text: t('preview.whiteboards', { count: preview.embedded_whiteboards }),
    })
  }
  if (preview?.embedded_databases) {
    leftOut.push({
      icon: <Table2 aria-hidden className={iconSm} />,
      text: t('preview.databases', { count: preview.embedded_databases }),
    })
  }
  if (preview?.citations) {
    hidden.push({
      icon: <Lightbulb aria-hidden className={iconSm} />,
      text: t('preview.citations', { count: preview.citations }),
    })
  }
  if (preview?.page_mentions) {
    hidden.push({
      icon: <Link2 aria-hidden className={iconSm} />,
      text: t('preview.pageMentions', { count: preview.page_mentions }),
    })
  }
  if (preview?.people) {
    hidden.push({
      icon: <AtSign aria-hidden className={iconSm} />,
      text: t('preview.people', { count: preview.people }),
    })
  }
  return (
    <section
      aria-live="polite"
      aria-busy={loading || undefined}
      className="grid gap-3 rounded-md border border-border-strong bg-subtle p-3.5"
    >
      <h3 className="flex items-start gap-2 font-semibold text-fg">
        <Globe aria-hidden className="mt-0.5 shrink-0 text-secondary-text" />
        {heading ?? t('preview.heading')}
      </h3>
      {!preview ? (
        <div className="grid gap-2 pl-6">
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/2" />
        </div>
      ) : (
        <ul
          className={cn(
            'grid gap-1.5 pl-6 text-sm text-fg-muted transition-opacity duration-(--duration-fast)',
            loading && 'opacity-60',
          )}
        >
          <li className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <FileText aria-hidden className={cn(iconSm, 'shrink-0')} />
            <span className="font-medium text-fg">{preview.title || t('untitled')}</span>
            {workspace.kind !== 'personal' && level ? <LevelTag level={level} /> : null}
          </li>
          {preview.include_subpages ? (
            <li className="flex items-center gap-2">
              <Files aria-hidden className={cn(iconSm, 'shrink-0')} />
              {preview.subpages
                ? t('preview.subpages', { count: preview.subpages })
                : t('preview.noSubpages')}
            </li>
          ) : null}
          <li className="flex items-center gap-2">
            <Paperclip aria-hidden className={cn(iconSm, 'shrink-0')} />
            {preview.attachments
              ? t('preview.attachments', { count: preview.attachments })
              : t('preview.noAttachments')}
          </li>
          {hidden.length ? (
            <li className="mt-1 grid gap-1">
              <span className="text-xs font-semibold text-fg-subtle">{t('preview.hidden')}</span>
              {hidden.map((entry) => (
                <span key={entry.text} className="flex items-center gap-2">
                  {entry.icon}
                  {entry.text}
                </span>
              ))}
            </li>
          ) : null}
          {leftOut.length ? (
            <li className="mt-1 grid gap-1">
              <span className="text-xs font-semibold text-fg-subtle">{t('preview.leftOut')}</span>
              {leftOut.map((entry) => (
                <span key={entry.text} className="flex items-center gap-2">
                  {entry.icon}
                  {entry.text}
                </span>
              ))}
            </li>
          ) : null}
          {inlineDatabases ? (
            <li className="flex items-start gap-2 font-medium text-fg">
              <Table2 aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
              {t('preview.inlineDatabases', { count: inlineDatabases })}
            </li>
          ) : null}
          {preview.databases ? (
            <li className="flex items-start gap-2 font-medium text-fg">
              <Table2 aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
              {t('preview.databaseValues', { count: preview.databases })}
            </li>
          ) : null}
          {preview.new_subpages || preview.new_attachments ? (
            <li className="font-medium text-fg">
              {t('preview.newOnes', {
                what: [
                  preview.new_subpages ? t('pending.pages', { count: preview.new_subpages }) : null,
                  preview.new_attachments
                    ? t('pending.files', { count: preview.new_attachments })
                    : null,
                ]
                  .filter(Boolean)
                  .join(t('pending.and')),
              })}
            </li>
          ) : null}
          <li className="mt-1 text-xs text-fg-subtle">
            {[
              preview.workspace_name_shown
                ? t('preview.workspaceShown', { name: workspace.name })
                : t('preview.workspaceHidden'),
              expiresAt
                ? t('preview.expires', { date: fullDate(expiresAt, i18n.language) })
                : expiresAt === null
                  ? t('preview.noExpiry')
                  : null,
              t('preview.comments'),
            ]
              .filter(Boolean)
              .join(' ')}
          </li>
        </ul>
      )}
    </section>
  )
}

// --- An existing link ---------------------------------------------------------

function ManageLink({
  workspace,
  page,
  link,
  onClose,
}: {
  workspace: Workspace
  page: SharedPage
  link: PublicLinkInfo
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('sharing')
  const notify = useToast()
  const update = useUpdatePublicLink(page.id)
  const revoke = useRevokePublicLink(page.id)
  const [confirmStop, setConfirmStop] = useState(false)
  const [includeSubpages, setIncludeSubpages] = useState(link.include_subpages)
  const [expiry, setExpiry] = useState<ExpiryChoice>(expiryChoiceOf(link.expires_at))
  const [date, setDate] = useState(link.expires_at ? toDateInput(link.expires_at) : '')
  const suspended = link.status === 'suspended'
  const takeOver = suspended && link.suspended_reason === 'cannot_publish'
  const pending = (link.pending_subpages ?? 0) + (link.pending_attachments ?? 0)
  // A link confirmed before databases showed their values publishes them once confirmed again.
  const valuesPending = Boolean(link.pending_database_values)
  // Pages or files added after publishing wait until someone reviews them.
  const [reviewing, setReviewing] = useState(false)
  const expiresAt = expiryFrom(expiry, date)
  const subpagesChanged = includeSubpages !== link.include_subpages
  const expiryChanged =
    expiry === 'date'
      ? date !== toDateInput(link.expires_at)
      : expiry !== expiryChoiceOf(link.expires_at)
  const resuming = suspended || reviewing
  // Showing more needs the preview first: sub-pages added, resuming, or what waits.
  const widening = resuming || (subpagesChanged && includeSubpages)
  const preview = usePublicLinkPreview(page.id, {
    includeSubpages,
    resume: resuming,
    enabled: widening,
  })

  function save() {
    const change: LinkChange = {}
    if (subpagesChanged) change.include_subpages = includeSubpages
    if (expiryChanged && expiresAt !== undefined) change.expires_at = expiresAt
    if (resuming) change.resume = true
    if (widening && preview.data) Object.assign(change, previewScope(preview.data))
    update.mutate(change, {
      onSuccess: () => {
        setReviewing(false)
        notify({
          title: takeOver
            ? t('manage.takenOver')
            : suspended
              ? t('manage.resumed')
              : reviewing
                ? t('manage.published')
                : t('manage.saved'),
        })
      },
    })
  }

  function stop() {
    revoke.mutate(undefined, {
      onSuccess: () => {
        setConfirmStop(false)
        onClose()
        notify({ title: t('manage.stopped'), description: t('manage.stoppedBody') })
      },
    })
  }

  const dirty = subpagesChanged || expiryChanged || resuming

  return (
    <>
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <LinkStatus link={link} />
        {link.status === 'active' && (pending > 0 || valuesPending) && !reviewing ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border border-border bg-subtle px-3 py-2.5 text-sm">
            <Clock aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
            <span className="min-w-0 flex-1 text-fg">
              {[
                pending > 0
                  ? pendingSentence(t, link.pending_subpages ?? 0, link.pending_attachments ?? 0)
                  : null,
                valuesPending ? t('pending.databaseValues') : null,
              ]
                .filter(Boolean)
                .join(' ')}
            </span>
            <Button size="sm" onClick={() => setReviewing(true)}>
              {t('pending.review')}
            </Button>
          </div>
        ) : null}
        {link.url ? (
          <div className="grid gap-1.5">
            <CopyField value={link.url} label={t('manage.address')} />
            {link.status === 'active' ? (
              <a
                href={link.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex w-fit items-center gap-1 text-sm font-medium text-secondary-text hover:underline"
              >
                <ExternalLink aria-hidden className={iconSm} />
                {t('manage.open')}
              </a>
            ) : null}
          </div>
        ) : null}
        <p className="text-sm text-fg-subtle">
          {[
            t('manage.views', { count: link.view_count }),
            link.last_viewed_at
              ? t('manage.lastViewed', { time: timeAgo(link.last_viewed_at, i18n.language) })
              : null,
            link.confirmed_by
              ? t('manage.sharedBy', {
                  name: link.confirmed_by.name,
                  date: fullDate(link.confirmed_at, i18n.language),
                })
              : null,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
        <div className="grid gap-3 border-t border-border pt-4">
          <h3 className="text-sm font-semibold">{t('manage.settings')}</h3>
          <LinkOptions
            includeSubpages={includeSubpages}
            onIncludeSubpages={setIncludeSubpages}
            expiry={expiry}
            onExpiry={setExpiry}
            date={date}
            onDate={setDate}
          />
        </div>
        {widening ? (
          <Exposure
            workspace={workspace}
            pageId={page.id}
            preview={preview.data}
            loading={preview.isPending || preview.isPlaceholderData}
            error={preview.error}
            expiresAt={expiresAt}
            heading={
              takeOver
                ? t('preview.headingTakeOver')
                : suspended
                  ? t('preview.headingResume')
                  : reviewing
                    ? t('preview.headingPending')
                    : t('preview.headingChange')
            }
          />
        ) : null}
        <ConfirmFailure error={update.error} />
      </DialogBody>
      <DialogFooter className="justify-between">
        <Button variant="ghost" className="text-danger-text" onClick={() => setConfirmStop(true)}>
          <CircleSlash aria-hidden className={iconSm} />
          {t('manage.stop')}
        </Button>
        <div className="flex gap-2">
          <DialogClose asChild>
            <Button>{t('close')}</Button>
          </DialogClose>
          {dirty ? (
            <Button
              variant="primary"
              loading={update.isPending}
              disabled={
                (widening && (!preview.data || preview.isPlaceholderData)) ||
                (expiry === 'date' && !expiresAt)
              }
              onClick={save}
            >
              {takeOver
                ? t('manage.takeOver')
                : suspended
                  ? t('manage.resume')
                  : reviewing
                    ? t('pending.publish')
                    : t('manage.save')}
            </Button>
          ) : null}
        </div>
      </DialogFooter>
      <ConfirmDialog
        open={confirmStop}
        onOpenChange={setConfirmStop}
        title={t('stop.title')}
        confirmLabel={t('stop.confirm')}
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={stop}
      >
        <p>{t('stop.body')}</p>
        <p>{t('stop.again')}</p>
      </ConfirmDialog>
    </>
  )
}

/** "3 new sub-pages and 2 new files are not public yet". */
export function pendingSentence(t: TFunction<'sharing'>, subpages: number, files: number): string {
  if (subpages && files) {
    return t('pending.both', {
      pages: t('pending.pages', { count: subpages }),
      files: t('pending.files', { count: files }),
    })
  }
  return subpages
    ? t('pending.onlyPages', { count: subpages })
    : t('pending.onlyFiles', { count: files })
}

function toDateInput(iso: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 10)
}

function LinkStatus({ link }: { link: PublicLinkInfo }) {
  const { t, i18n } = useTranslation('sharing')
  if (link.status === 'active') {
    return (
      <p className="flex items-start gap-2 text-md text-fg">
        <span
          aria-hidden
          className="mt-1.5 size-2 shrink-0 rounded-full bg-success shadow-[0_0_0_3px_var(--color-success-soft)]"
        />
        <span>
          <span className="font-semibold">{t('status.active')}</span>{' '}
          {link.expires_at
            ? t('status.activeUntil', { date: fullDate(link.expires_at, i18n.language) })
            : t('status.activeForever')}
        </span>
      </p>
    )
  }
  const body =
    link.status === 'suspended'
      ? link.suspended_reason === 'cannot_publish'
        ? t('status.suspended.cannot_publish', {
            name: link.confirmed_by?.name ?? t('status.someone'),
          })
        : t(`status.suspended.${link.suspended_reason ?? 'other'}`)
      : link.status === 'expired'
        ? t('status.expired', {
            date: link.expires_at ? fullDate(link.expires_at, i18n.language) : '',
          })
        : t('status.unavailable')
  return (
    <Callout tone="warning" label={t(`status.${link.status}Label`)}>
      {body}
    </Callout>
  )
}

// --- Readers and people who cannot share --------------------------------------

function PublishedAbove({ workspace, viaPageId }: { workspace: Workspace; viaPageId: string }) {
  const { t } = useTranslation('sharing')
  const via = usePage(viaPageId)
  const projects = useProjects(workspace.id).data
  const slug = projects?.find((project) => project.id === via.data?.project_id)?.slug
  const title = via.data ? via.data.title || t('untitled') : null
  return (
    <DialogBody className="space-y-3">
      <p className="flex items-start gap-2 text-fg">
        <Globe aria-hidden className="mt-0.5 shrink-0 text-secondary-text" />
        {t('reader.public')}
      </p>
      <p>
        {title && slug ? (
          <Trans
            t={t}
            i18nKey="above.body"
            values={{ title }}
            components={{
              a: (
                <Link
                  to={pagePaths.page(workspace.slug, slug, viaPageId)}
                  className="font-medium text-secondary-text hover:underline"
                />
              ),
            }}
          />
        ) : (
          t('above.bodyHidden')
        )}
      </p>
    </DialogBody>
  )
}

function PublishedForReader() {
  const { t } = useTranslation('sharing')
  return (
    <DialogBody className="space-y-3">
      <p className="flex items-start gap-2 text-fg">
        <Globe aria-hidden className="mt-0.5 shrink-0 text-secondary-text" />
        {t('reader.public')}
      </p>
      <p>{t('reader.manageHint')}</p>
    </DialogBody>
  )
}

/** Says why this person cannot publish, and who can change that, instead of failing. */
function CannotShare({ workspace, page }: { workspace: Workspace; page: SharedPage }) {
  const { t } = useTranslation('sharing')
  const instance = useInstance()
  const offOnInstance = instance.data !== undefined && !hasCapability(instance.data, 'public_links')
  // The refusal of a preview says why: the setting, the role or the level.
  const preview = usePublicLinkPreview(page.id, {
    includeSubpages: false,
    enabled: instance.data !== undefined && !offOnInstance,
  })
  const admin = workspace.role === 'owner' || workspace.role === 'admin'
  const code = isApiError(preview.error) ? preview.error.code : null
  const role = isApiError(preview.error) ? String(preview.error.params.role ?? '') : ''

  let body: ReactNode
  if (instance.isPending || (!offOnInstance && preview.isPending)) {
    body = <Skeleton className="w-3/4" />
  } else if (offOnInstance || code === 'public_link.disabled_on_instance') {
    body = t('cannot.instance')
  } else if (code === 'public_link.disabled') {
    body = admin ? (
      <Trans
        t={t}
        i18nKey="cannot.workspaceAdmin"
        components={{
          a: (
            <Link
              to={paths.settings(
                workspace.slug,
                workspace.kind === 'personal' ? 'sharing' : 'allowed',
              )}
              className="font-medium text-secondary-text hover:underline"
            />
          ),
        }}
      />
    ) : (
      t('cannot.workspace')
    )
  } else if (code === 'permission.role_required') {
    body = role === 'admin' ? t('cannot.admins') : t('cannot.editors')
  } else if (code === 'permission.level_above_clearance') {
    body = t('cannot.clearance')
  } else if (code === 'public_link.page_in_trash') {
    body = t('cannot.trash')
  } else {
    body = preview.error ? errorMessage(preview.error) : t('cannot.other')
  }

  return (
    <>
      <DialogBody className="space-y-3">
        <p className="flex items-start gap-2 font-medium text-fg">
          <CircleSlash aria-hidden className="mt-0.5 shrink-0 text-fg-subtle" />
          {t('cannot.title')}
        </p>
        <p>{body}</p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('close')}</Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}
