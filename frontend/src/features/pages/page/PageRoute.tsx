import { useQuery } from '@tanstack/react-query'
import {
  Ellipsis,
  Eye,
  Files,
  Flag,
  FolderInput,
  History,
  ImagePlus,
  Link2,
  LockKeyhole,
  Printer,
  RotateCw,
  SmilePlus,
  Trash2,
} from 'lucide-react'
import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { unreached } from '@/features/app/waiting'
import { useAway } from '@/lib/offline'
import { inApp } from '@/lib/server'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { Trans, useTranslation } from 'react-i18next'
import { OpenBesideItem } from '@/features/beside/OpenBesideItem'
import { Link, Navigate, useLocation, useParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Presence } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  MenuReturnFocus,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { CarryOverDialog, CarryOverItem } from '@/features/databases/row/CarryOverItem'
import { RowPast } from '@/features/databases/row/RowPast'
import { SaveAsTemplateItem } from '@/features/databases/templates/SaveAsTemplateItem'
import { CommentRail, CommentsColumn } from '@/features/comments/CommentRail'
import { CommentsButton } from '@/features/comments/CommentsButton'
import { CommentsProvider } from '@/features/comments/CommentsContext'
import { CommentsPanel } from '@/features/comments/CommentsPanel'
import { FavouriteMenuItem } from '@/features/sidebar/FavouriteControls'
import { ShowInGraphItem } from '@/features/graph/ShowInGraph'
import { PageReviewLine } from '@/features/health/PageReviewLine'
import { useRecordProgress } from '@/features/home/progress'
import { useMembers } from '@/features/people/api'
import { PagePrivacy, PrivateStrip } from './PagePrivacy'
import { ShareControl } from '@/features/sharing/ShareControl'
import { PagePublishButton } from '@/features/sites/PagePublishButton'
import { ProjectHomeItem } from './ProjectHomeItem'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { RowChat, RowChatButton } from '@/features/conversations/view/RowChat'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useDeletedPeople } from '@/features/conversations/api'
import { ReportDialog } from '@/features/reports/ReportDialog'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { usePhone } from '@/lib/layout'
import {
  pageKeys,
  ROW_PAGE_REFRESH_MS,
  usePage,
  useRestorePage,
  useRefreshPage,
  useUpdatePage,
} from '../api'
import type { PageOut } from '../api'
import { EmbeddedList } from '@/features/embeds/EmbeddedList'
import type { EditorControls, PagePerson } from '../editor/types'
import { IconPicker } from '../IconPicker'
import { pagePaths } from '../paths'
import { rememberPage } from '../recent'
import { canEdit as roleCanEdit } from '../roles'
import { shortDate, timeAgo } from '../time'
import { MoveDialog } from '../tree/MoveDialog'
import { usePageActions } from '../usePageActions'
import { DuplicateItems } from '../DuplicateItems'
import { CoverPicker, PageCover } from './Cover'
import { printPage } from './print'
import { SaveTemplateDialog } from '../templates/SaveTemplateDialog'
import { useOpenTemplateGallery } from '../templates/galleryContext'
import { PageDisplayMenu } from './PageDisplayMenu'
import { LockedStrip, PageLockItem } from './PageLock'
import { LevelControl } from './LevelControl'
import { NoAccessNotice, RefusedNotice, SignedOutNotice, TrashedNotice } from './PageNotices'
import { PageSections } from './PageSections'
import { PageBody } from './PageBody'
import { PageSummary } from './PageSummary'
import { PageVerification } from './PageVerification'
import { SyncIndicator } from './SyncIndicator'
import { hasPendingWork, isStopped } from './syncStatus'
import { uploadAttachment } from './upload'
import type { SyncStatus } from './syncStatus'
import { useTitleFocus } from './holdTyping'
import { KeptTyping, SavedDocument, useKeepPage } from './OfflinePage'
import { TitleField } from './TitleField'
import { recordVisit, VisitsDialog } from './VisitsDialog'
import { VersionsPanel } from './VersionsPanel'

// A redacted snapshot loads only when a page is shown without its live document.
const RevisionDocument = lazyWithRecovery(() => import('../editor/RevisionDocument'))
const HtmlPageBody = lazyWithRecovery(() => import('@/features/htmlPages/HtmlPageBody'))
// A database page shows its views; a row shows its properties above its content.
const DatabaseScreen = lazyWithRecovery(() => import('@/features/databases/DatabaseScreen'))
const RowPageProperties = lazyWithRecovery(() =>
  import('@/features/databases/row/RowProperties').then((module) => ({
    default: module.RowPageProperties,
  })),
)

const RowPageToolbar = lazyWithRecovery(() =>
  import('@/features/databases/row/RowPageToolbar').then((module) => ({
    default: module.RowPageToolbar,
  })),
)

/** The settings of the page that the switches of its menu change. */
// Picks up renames, level changes and trashing by other people.
const REFRESH_MS = 20_000
const TRASH_DAYS = 30

/** /w/:workspace/p/:project/pages/:pageId */
export function PageRoute() {
  const { project, pageId } = useParams()
  return <PageScreen projectSlug={project} pageId={pageId} />
}

interface PageScreenProps {
  projectSlug: string | undefined
  pageId: string | undefined
  /** The project that opens on this page, by name: the page is shown at the project's address. */
  homeOf?: string
  /** Shown in place of a home page that is gone. */
  fallback?: ReactNode
}

export function PageScreen({ projectSlug: slug, pageId, homeOf, fallback }: PageScreenProps) {
  const { t } = useTranslation('pages')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)
  const [signedOut, setSignedOut] = useState(false)
  const page = usePage(pageId, {
    refetchInterval: ({ state: { data } }) =>
      signedOut
        ? false
        : data?.kind === 'database' || data?.kind === 'row'
          ? ROW_PAGE_REFRESH_MS
          : REFRESH_MS,
  })

  const projectHref = project ? paths.project(workspace.slug, project.slug) : undefined
  const visiblePage = page.isError ? undefined : page.data
  // A page or a database that opened counts for the first steps of someone it was shared with.
  useRecordProgress(
    workspace.id,
    'opened',
    Boolean(project && visiblePage?.project_id === project.id),
  )
  usePageTitle(
    ...(homeOf
      ? [homeOf]
      : [
          ...(project && projectHref ? [{ label: project.name, href: projectHref }] : []),
          ...(visiblePage?.breadcrumbs.map((crumb) => ({
            label: [crumb.icon, crumb.title || t('untitled')].filter(Boolean).join(' '),
            href: project ? pagePaths.page(workspace.slug, project.slug, crumb.id) : undefined,
          })) ?? []),
          visiblePage
            ? [visiblePage.icon, visiblePage.title || t('untitled')].filter(Boolean).join(' ')
            : '',
        ]),
  )

  if (projects.isPending || page.isPending) return <PageSkeleton />
  // In the app a server that does not answer takes nothing away that is still in memory: what may
  // not be shown without it is not (lib/offline.ts).
  if (projects.isError && !(inApp && projects.data))
    return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (page.isError && !(inApp && page.data && unreached(page.error))) {
    if (isApiError(page.error, 404) || isApiError(page.error, 403)) {
      if (fallback) return fallback
      return page.data ? <AccessLost projectHref={projectHref} /> : <NotFoundPage />
    }
    return <LoadError error={page.error} onRetry={page.refetch} />
  }
  if (fallback && (page.data.trashed_at || page.data.project_id !== project?.id)) return fallback
  // Moved to another project: follow it there.
  const home = projects.data.find((item) => item.id === page.data.project_id)
  if (!home) return <NotFoundPage />
  if (home.slug !== slug) {
    return <Navigate to={pagePaths.page(workspace.slug, home.slug, page.data.id)} replace />
  }

  if (page.data.kind === 'database') {
    return (
      <Suspense fallback={<PageSkeleton />}>
        <DatabaseScreen key={page.data.id} workspace={workspace} project={home} page={page.data} />
      </Suspense>
    )
  }

  return (
    <PageView
      key={page.data.id}
      workspace={workspace}
      project={home}
      page={page.data}
      onSignedOut={setSignedOut}
    />
  )
}

function PageView({
  workspace,
  project,
  page,
  onSignedOut,
}: {
  workspace: Workspace
  project: Project
  page: PageOut
  onSignedOut: (signedOut: boolean) => void
}) {
  const { t, i18n } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const { t: tMemories } = useTranslation('memories')
  const location = useLocation()
  const notify = useToast()
  const me = useMe().data!
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const actions = usePageActions(workspace, project)
  const restore = useRestorePage()
  const update = useUpdatePage()
  const setIcon = (icon: string | null) =>
    update.mutate(
      { pageId: page.id, icon },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) }),
      },
    )
  const phone = usePhone()
  const offlineUpdates = useRef<Uint8Array[]>([])
  const controlsRef = useRef<EditorControls | null>(null)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [people, setPeople] = useState<PagePerson[]>([])
  const [writable, setWritable] = useState(false)
  // Writing stopped or came back while the page was open: an editor elsewhere may have
  // locked or unlocked it.
  const refreshPage = useRefreshPage(page.id)
  const wasWritable = useRef(false)
  const thoughtLocked = Boolean(page.locked_at)
  const onWritable = useCallback(
    (next: boolean) => {
      setWritable(next)
      if (next ? thoughtLocked : wasWritable.current) refreshPage()
      wasWritable.current = next
    },
    [refreshPage, thoughtLocked],
  )
  // The editor has the page once it was in step with the server.
  const [met, setMet] = useState(false)
  if (!met && (status.kind === 'saved' || status.kind === 'saving')) setMet(true)
  useKeepPage(page.id, status.kind === 'saved')
  const [liveHasContent, setLiveHasContent] = useState(false)
  const [snapshotHasContent, setSnapshotHasContent] = useState(false)
  const hasContent = status.kind === 'snapshot' ? snapshotHasContent : liveHasContent
  const [titlePending, setTitlePending] = useState(false)
  // A row whose page has tabs shows its properties in place of the text.
  const [bodyHidden, setBodyHidden] = useState(false)
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [visitsOpen, setVisitsOpen] = useState(false)
  const [reporting, setReporting] = useState(false)
  const { t: tReports } = useTranslation('reports')
  const { t: tChat } = useTranslation('conversations')
  const deleted = useDeletedPeople(workspace.id).data
  const [savingTemplate, setSavingTemplate] = useState(false)
  const [carrying, setCarrying] = useState(false)
  const openGallery = useOpenTemplateGallery()
  const [privacyOpen, setPrivacyOpen] = useState(false)
  const [moving, setMoving] = useState(false)
  const [iconOpen, setIconOpen] = useState(false)
  const [coverOpen, setCoverOpen] = useState(false)
  const [editingSources, setEditingSources] = useState(false)
  const [askingRedo, setAskingRedo] = useState(false)
  // Dialogs and pickers chosen in the menu open once it gave the focus back to its button,
  // and give it back there when they close.
  const { trigger: menuTrigger, ...afterMenu } = useOpenAfterMenu()
  // Uploads in flight, each with how far it got.
  const [uploads, setUploads] = useState<Map<number, number>>(() => new Map())
  const levelRef = useRef(page.level_rank)
  useEffect(() => {
    levelRef.current = page.level_rank
  }, [page.level_rank])
  const uploadFile = useCallback(
    async (file: File) => {
      const id = Math.random()
      const track = (fraction: number | null) =>
        setUploads((current) => {
          const next = new Map(current)
          if (fraction === null) next.delete(id)
          else next.set(id, fraction)
          return next
        })
      track(0)
      try {
        return await uploadAttachment(file, page.project_id, levelRef.current, track, page.id)
      } catch (error) {
        notify({
          tone: 'error',
          title: t('upload.failed', { name: file.name }),
          description: errorMessage(error),
        })
        throw error
      } finally {
        track(null)
      }
    },
    [page.project_id, page.id, notify, t],
  )
  const uploadProgress =
    uploads.size > 0
      ? [...uploads.values()].reduce((sum, value) => sum + value, 0) / uploads.size
      : null

  const isRow = page.kind === 'row'
  const isHtml = page.kind === 'html'
  // Documents and database rows have a cover above their title.
  const takesCover = page.kind === 'doc' || isRow
  const wide = isHtml || (page.full_width ?? true)
  const isPersonal = workspace.kind === 'personal'
  const trashed = page.trashed_at !== null
  const [chatOpen, setChatOpen] = useState(false)
  const reportable = !isPersonal && !trashed && page.created_by_id !== me.user.id
  const chats = isRow && !page.private && !trashed && !isPersonal
  const mayEdit = roleCanEdit(page.role)
  const canEdit = mayEdit && !trashed && status.kind !== 'snapshot'
  const stopped = isStopped(status)
  const lockable = page.kind === 'doc' || isHtml
  const locked = lockable && Boolean(page.locked_at)
  // Nothing of the page changes here: the connection stopped, or an editor locked it.
  const held = stopped || locked
  // Nor in the app while the server is away: the text would have nobody to agree with.
  const away = useAway() !== null
  const closed = held || away
  const { requestFocus, onEditorReady } = useTitleFocus(canEdit && !closed)
  // The header actions stay quiet until the header is pointed at or focused; a page without a
  // title yet shows them, so a person meets them when the page is new.
  const headerAction = cn(
    'text-fg-subtle transition-opacity duration-(--duration-fast)',
    page.title
      ? 'opacity-0 group-focus-within/header:opacity-100 group-hover/header:opacity-100 pointer-coarse:opacity-100 data-[state=open]:opacity-100'
      : 'opacity-100',
  )
  const shownStatus: SyncStatus =
    titlePending && status.kind === 'saved' ? { kind: 'saving' } : status
  const arrival = location.state as { created?: boolean; typing?: number } | null
  const created = arrival?.created === true

  useEffect(() => onSignedOut(status.kind === 'unauthenticated'), [status.kind, onSignedOut])
  useEffect(() => rememberPage(workspace.id, page.id), [workspace.id, page.id])
  useEffect(() => {
    if (!trashed) recordVisit(page.id)
  }, [page.id, trashed])

  // Leaving with changes on their way asks first.
  const pending = hasPendingWork(shownStatus)
  useEffect(() => {
    if (!pending) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [pending])

  const onStatus = useCallback((next: SyncStatus) => setStatus(next), [])
  const resumeEditing = useCallback(() => setStatus({ kind: 'loading' }), [])
  const onPeople = useCallback((next: PagePerson[]) => setPeople(next), [])

  const nameOf = (id: string | null) => {
    if (!id) return null
    if (id === me.user.id) return me.user.name
    return (
      members.data?.find((member) => member.user_id === id)?.name ??
      (deleted?.includes(id) ? tChat('people.deletedAccount') : null)
    )
  }
  // Who wrote it in the product it was brought in from, and has no account here.
  const nameThere = (name: string | null | undefined) =>
    name ? t('page.fromImport', { name }) : null
  const editedBy = nameOf(page.updated_by_id) ?? nameThere(page.origin?.editor)
  const createdBy = nameOf(page.created_by_id) ?? nameThere(page.origin?.author)
  const editors = people.filter((person) => person.canEdit)
  const presenceLabel =
    editors.length === people.length
      ? tCommon('presence.editing', { count: people.length })
      : editors.length === 0
        ? tCommon('presence.viewing', { count: people.length })
        : t('presence.mixed', { editing: editors.length, viewing: people.length - editors.length })
  const purgeDate = page.trashed_at
    ? shortDate(
        new Date(Date.parse(page.trashed_at) + TRASH_DAYS * 86_400_000).toISOString(),
        i18n.language,
      )
    : ''

  const metadata = (
    <span className="text-sm leading-normal text-fg-subtle [&_b]:font-medium [&_b]:text-fg-muted">
      {editedBy ? (
        <Trans
          t={tCommon}
          i18nKey="page.edited"
          values={{ time: timeAgo(page.updated_at, i18n.language), name: editedBy }}
          components={{ b: <b /> }}
        />
      ) : (
        t('page.edited', { time: timeAgo(page.updated_at, i18n.language) })
      )}
      {createdBy && !isPersonal ? (
        <>
          <DotSeparator className="mx-1.5 align-middle" />
          <Trans
            t={tCommon}
            i18nKey="page.created"
            values={{ name: createdBy, date: shortDate(page.created_at, i18n.language) }}
            components={{ b: <b /> }}
          />
        </>
      ) : null}
      {hasContent && page.kind === 'doc' && !trashed ? (
        <PageReviewLine pageId={page.id} canEdit={canEdit && !closed} />
      ) : null}
      {isHtml ? null : (
        <>
          <DotSeparator className="mx-1.5 align-middle" />
          <SyncIndicator
            status={shownStatus}
            readOnly={!canEdit || !writable}
            uploadProgress={uploadProgress}
          />
        </>
      )}
    </span>
  )

  return (
    <MenuReturnFocus value={afterMenu.returnFocus}>
      <CommentsProvider
        workspace={workspace}
        page={page}
        canAnchor={canEdit && writable && !closed}
        textReady={isHtml || status.kind !== 'loading'}
        initialThreadId={new URLSearchParams(location.search).get('thread')}
      >
        {isRow ? (
          <Suspense fallback={null}>
            <RowPageToolbar workspace={workspace} project={project} rowId={page.id} />
          </Suspense>
        ) : null}
        {isPersonal ? null : (
          <TopBarSlot slot="level">
            <LevelControl workspace={workspace} page={page} canChange={canEdit} />
          </TopBarSlot>
        )}
        {people.length > 0 ? (
          <TopBarSlot slot={isRow ? 'actions' : 'presence'}>
            <Presence
              people={people.map((person) => ({
                name: person.name,
                userId: person.id,
                idle: !person.canEdit,
              }))}
              label={presenceLabel}
              labelClassName="hidden min-[1240px]:inline"
            />
          </TopBarSlot>
        ) : null}
        {isRow ? (
          <TopBarSlot slot="actions">
            <span className="hidden shrink-0 text-xs text-fg-subtle xl:inline-flex">
              <SyncIndicator
                status={shownStatus}
                readOnly={!canEdit || !writable}
                uploadProgress={uploadProgress}
              />
            </span>
          </TopBarSlot>
        ) : null}
        <TopBarSlot slot="actions">
          {trashed ? null : page.private ? (
            <Button size="sm" variant="secondary" onClick={() => setPrivacyOpen(true)}>
              {t('privacy.share')}
            </Button>
          ) : (
            <>
              {isHtml ? null : <ShareControl workspace={workspace} page={page} />}
              {canEdit && !stopped && lockable && (
                <PagePublishButton project={project} workspace={workspace.slug} pageId={page.id} />
              )}
            </>
          )}
          {chats ? (
            <RowChatButton
              rowId={page.id}
              open={chatOpen}
              onToggle={() => setChatOpen(!chatOpen)}
            />
          ) : null}
          <CommentsButton />
          {/* On a phone the history is in the menu: the title needs the room. */}
          {phone ? null : (
            <IconButton
              label={t('versions.title')}
              icon={<History aria-hidden />}
              onClick={() => setVersionsOpen(true)}
            />
          )}
          {
            <DropdownMenu>
              <DropdownMenuTrigger asChild ref={menuTrigger}>
                <IconButton label={tCommon('page.actions')} icon={<Ellipsis aria-hidden />} />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" onCloseAutoFocus={afterMenu.onCloseAutoFocus}>
                {phone ? (
                  <FavouriteMenuItem
                    target={{ kind: 'page', target_id: page.id }}
                    name={page.title || t('untitled')}
                  />
                ) : null}
                <OpenBesideItem path={location.pathname} />
                {(page.kind === 'doc' || isHtml) &&
                canEdit &&
                !page.private &&
                (page.created_by_id === me.user.id ||
                  page.role === 'admin' ||
                  page.role === 'owner') ? (
                  <DropdownMenuItem
                    icon={<LockKeyhole aria-hidden />}
                    onSelect={() => afterMenu.later(() => setPrivacyOpen(true))}
                  >
                    {t('privacy.make')}
                  </DropdownMenuItem>
                ) : null}
                <ShowInGraphItem type="page" id={page.id} />
                {isHtml ? null : (
                  <DropdownMenuItem
                    icon={<Printer aria-hidden />}
                    onSelect={() => afterMenu.later(printPage)}
                  >
                    {t('print')}
                  </DropdownMenuItem>
                )}
                {phone && !canEdit ? (
                  <DropdownMenuItem
                    icon={<History aria-hidden />}
                    onSelect={() => afterMenu.later(() => setVersionsOpen(true))}
                  >
                    {t('versions.title')}
                  </DropdownMenuItem>
                ) : null}
                {reportable ? (
                  <DropdownMenuItem
                    icon={<Flag aria-hidden />}
                    onSelect={() => afterMenu.later(() => setReporting(true))}
                  >
                    {tReports('report')}
                  </DropdownMenuItem>
                ) : null}
                {canEdit ? (
                  <>
                    <DropdownMenuSeparator />
                    {locked ? null : (
                      <PageDisplayMenu
                        page={page}
                        projectName={project.name}
                        showWidth={!phone && !isHtml}
                      />
                    )}
                    {lockable ? <PageLockItem page={page} /> : null}
                    <DropdownMenuSeparator />
                    {closed ? null : (
                      <DropdownMenuItem
                        icon={<SmilePlus aria-hidden />}
                        onSelect={() => afterMenu.later(() => setIconOpen(true))}
                      >
                        {page.icon ? t('icon.change') : t('icon.add')}
                      </DropdownMenuItem>
                    )}
                    {closed || !takesCover ? null : (
                      <DropdownMenuItem
                        icon={<ImagePlus aria-hidden />}
                        onSelect={() => afterMenu.later(() => setCoverOpen(true))}
                      >
                        {page.cover ? t('cover.change') : t('cover.add')}
                      </DropdownMenuItem>
                    )}
                    {!closed && isRow && page.parent_id ? (
                      <>
                        <SaveAsTemplateItem
                          rowId={page.id}
                          databaseId={page.parent_id}
                          title={page.title}
                        />
                        <CarryOverItem
                          rowId={page.id}
                          onOpen={() => afterMenu.later(() => setCarrying(true))}
                        />
                      </>
                    ) : null}
                    {!closed && page.kind === 'doc' ? (
                      <DropdownMenuItem
                        icon={<Files aria-hidden />}
                        onSelect={() => afterMenu.later(() => setSavingTemplate(true))}
                      >
                        {t('templates.save')}
                      </DropdownMenuItem>
                    ) : null}
                    <ProjectHomeItem project={project} page={page} />
                    {!closed ? (
                      <>
                        <DropdownMenuItem
                          icon={<Link2 aria-hidden />}
                          onSelect={() => afterMenu.later(() => setEditingSources(true))}
                        >
                          {tMemories('summary.sources.add')}
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          icon={<RotateCw aria-hidden />}
                          onSelect={() => afterMenu.later(() => setAskingRedo(true))}
                        >
                          {tMemories('summary.askRedo')}
                        </DropdownMenuItem>
                      </>
                    ) : null}
                    <DuplicateItems
                      page={page}
                      onDuplicate={(all) => actions.duplicatePage(page, all)}
                    />
                    <DropdownMenuItem
                      icon={<FolderInput aria-hidden />}
                      onSelect={() => afterMenu.later(() => setMoving(true))}
                    >
                      {t('tree.moveTo')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      icon={<History aria-hidden />}
                      onSelect={() => afterMenu.later(() => setVersionsOpen(true))}
                    >
                      {t('versions.title')}
                    </DropdownMenuItem>
                    {isPersonal ? null : (
                      <DropdownMenuItem
                        icon={<Eye aria-hidden />}
                        onSelect={() => afterMenu.later(() => setVisitsOpen(true))}
                      >
                        {t('visits.title')}
                      </DropdownMenuItem>
                    )}
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      icon={<Trash2 aria-hidden />}
                      onSelect={() => actions.trashPage(page)}
                    >
                      {t('tree.trash')}
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          }
        </TopBarSlot>

        <CommentsColumn
          wide={wide}
          className="px-5 pt-6 pb-40 text-lg leading-relaxed sm:pt-12"
          column={cn(
            'mx-auto w-full sm:px-16',
            wide
              ? 'max-w-full xl:px-24'
              : isRow
                ? 'max-w-[760px]'
                : 'max-w-[calc(var(--measure)+var(--space-16)*2)]',
          )}
        >
          {privacyOpen ? (
            <PagePrivacy page={page} userId={me.user.id} close={() => setPrivacyOpen(false)} />
          ) : null}
          {page.private ? (
            <PrivateStrip pageId={page.id} userId={me.user.id} open={() => setPrivacyOpen(true)} />
          ) : null}
          <PageCover
            page={page}
            canEdit={canEdit && !closed}
            open={coverOpen}
            onOpenChange={setCoverOpen}
          />
          <div className="group/header relative">
            {canEdit && !closed && (!page.icon || (takesCover && !page.cover)) ? (
              <div
                className={cn(
                  'flex flex-wrap items-center gap-0.5',
                  page.private ? '-ml-2 mb-2' : 'absolute -top-8 -left-2',
                )}
              >
                {page.icon ? null : (
                  <IconPicker
                    value={null}
                    onChange={setIcon}
                    open={iconOpen}
                    onOpenChange={setIconOpen}
                  >
                    <Button size="xs" variant="ghost" className={headerAction}>
                      <SmilePlus aria-hidden className={iconSm} />
                      {t('icon.add')}
                    </Button>
                  </IconPicker>
                )}
                {takesCover && !page.cover ? (
                  <CoverPicker page={page} open={coverOpen} onOpenChange={setCoverOpen}>
                    <Button size="xs" variant="ghost" className={headerAction}>
                      <ImagePlus aria-hidden className={iconSm} />
                      {t('cover.add')}
                    </Button>
                  </CoverPicker>
                ) : null}
              </div>
            ) : null}
            {page.icon ? (
              canEdit && !closed ? (
                <IconPicker
                  value={page.icon}
                  onChange={setIcon}
                  open={iconOpen}
                  onOpenChange={setIconOpen}
                >
                  <button
                    type="button"
                    aria-label={t('icon.change')}
                    className="mb-2 -ml-1 grid min-h-14 min-w-14 cursor-pointer place-items-center rounded-md text-4xl leading-none transition-colors duration-(--duration-fast) ease-out hover:bg-muted focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    {page.icon}
                  </button>
                </IconPicker>
              ) : (
                <span aria-hidden className="mb-2 block text-4xl leading-none">
                  {page.icon}
                </span>
              )
            ) : null}
            <TitleField
              page={page}
              editable={canEdit && !closed}
              autoFocus={created}
              typing={arrival?.typing}
              onEnter={requestFocus}
              onPendingChange={setTitlePending}
              className={
                isRow
                  ? 'text-[1.625rem] leading-tight font-bold tracking-display sm:text-[2rem]'
                  : undefined
              }
            />
          </div>
          {!isRow &&
            (hasContent ? (
              <PageVerification page={page} userId={me.user.id} canEdit={canEdit} closed={stopped}>
                {metadata}
              </PageVerification>
            ) : (
              <div className="mt-3">{metadata}</div>
            ))}
          {locked && !trashed ? <LockedStrip page={page} canUnlock={canEdit} /> : null}
          {!trashed ? (
            <PageSummary
              page={page}
              workspace={workspace}
              canEdit={canEdit && !closed}
              editingSources={editingSources}
              onEditingSourcesChange={setEditingSources}
              askingRedo={askingRedo}
              onAskingRedoChange={setAskingRedo}
            />
          ) : null}

          {isRow ? (
            <Suspense fallback={null}>
              <RowPageProperties
                workspace={workspace}
                project={project}
                rowId={page.id}
                showDatabaseLink={false}
                editable={canEdit && !closed}
                onBodyHidden={setBodyHidden}
                ownLayout={page.display_overrides?.page_layout}
              />
            </Suspense>
          ) : null}

          {trashed ? (
            <TrashedNotice
              canRestore={mayEdit}
              restoring={restore.isPending}
              purgeDate={purgeDate}
              onRestore={() =>
                restore.mutate(page.id, {
                  onSuccess: () =>
                    notify({ title: t('trash.restored', { title: page.title || t('untitled') }) }),
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('trash.restoreFailed'),
                      description: errorMessage(error),
                    }),
                })
              }
            />
          ) : status.kind === 'unauthenticated' ? (
            <SignedOutNotice
              unsent={status.unsent}
              onReconnect={() => controlsRef.current?.reconnect()}
            />
          ) : status.kind === 'forbidden' ? (
            <NoAccessNotice
              unsent={status.unsent}
              projectHref={paths.project(workspace.slug, project.slug)}
            />
          ) : status.kind === 'tooLarge' || status.kind === 'rateLimited' ? (
            <RefusedNotice status={status} onReconnect={() => controlsRef.current?.reconnect()} />
          ) : null}

          <KeptTyping pageId={page.id} />
          {isHtml ? (
            <Suspense fallback={<EditorSkeleton />}>
              <HtmlPageBody page={page} canEdit={canEdit && !held} onReady={onEditorReady} />
            </Suspense>
          ) : (
            <PageBody
              workspace={workspace}
              className={bodyHidden ? 'hidden' : 'mt-6'}
              fallback={<EditorSkeleton />}
              replacement={
                status.kind === 'snapshot' ? (
                  <RedactedDocument
                    pageId={page.id}
                    onRestored={resumeEditing}
                    onContentChange={setSnapshotHasContent}
                  />
                ) : away && !met ? (
                  <SavedDocument
                    pageId={page.id}
                    fallback={<EditorSkeleton />}
                    onContentChange={setLiveHasContent}
                  />
                ) : undefined
              }
              offlineUpdates={offlineUpdates}
              pageId={page.id}
              openTemplates={() => openGallery('page', project, page)}
              writing={{
                workspaceId: workspace.id,
                workspaceSlug: workspace.slug,
                levelRank: page.level_rank,
                active: !trashed && !closed,
              }}
              user={{ id: me.user.id, name: me.user.name }}
              canEdit={canEdit}
              editable={canEdit && !closed}
              onStatus={onStatus}
              onWriteCapability={onWritable}
              onPeople={onPeople}
              onContentChange={isRow ? undefined : setLiveHasContent}
              controlsRef={controlsRef}
              onReady={onEditorReady}
              uploadFile={uploadFile}
            />
          )}
          {!isHtml && <EmbeddedList workspace={workspace} pageId={page.id} />}
          <div className="print:hidden">
            <PageSections workspace={workspace} page={page} />
            {page.kind === 'row' ? (
              <div className="mt-6 empty:hidden">
                <RowPast workspace={workspace} rowId={page.id} />
              </div>
            ) : null}
          </div>
          <CommentRail />
        </CommentsColumn>

        <VersionsPanel
          key={page.id}
          pageId={page.id}
          canEdit={canEdit && !locked}
          canCompare={page.kind === 'doc' || page.kind === 'row'}
          open={versionsOpen}
          onOpenChange={setVersionsOpen}
        />
        {visitsOpen ? (
          <VisitsDialog
            workspaceId={workspace.id}
            pageId={page.id}
            onClose={() => setVisitsOpen(false)}
          />
        ) : null}
        {reporting ? (
          <ReportDialog
            target={{ kind: 'page', id: page.id }}
            onClose={() => setReporting(false)}
          />
        ) : null}
        {moving ? (
          <MoveDialog
            workspace={workspace}
            project={project}
            page={page}
            onClose={() => setMoving(false)}
          />
        ) : null}
        {carrying && canEdit ? (
          <CarryOverDialog rowId={page.id} title={page.title} onClose={() => setCarrying(false)} />
        ) : null}
        {savingTemplate && canEdit ? (
          <SaveTemplateDialog
            page={page}
            workspaceId={workspace.id}
            personalWorkspace={isPersonal}
            onClose={() => setSavingTemplate(false)}
          />
        ) : null}
        <CommentsPanel />
        {chats ? (
          <DockedPanel
            label={t('rowChat')}
            open={chatOpen}
            onOpenChange={setChatOpen}
            className="overflow-y-hidden"
          >
            {chatOpen ? (
              <RowChat rowId={page.id} workspace={workspace} onClose={() => setChatOpen(false)} />
            ) : null}
          </DockedPanel>
        ) : null}
      </CommentsProvider>
    </MenuReturnFocus>
  )
}

function RedactedDocument({
  pageId,
  onRestored,
  onContentChange,
}: {
  pageId: string
  onRestored: () => void
  onContentChange: (hasContent: boolean) => void
}) {
  const snapshot = useQuery({
    queryKey: [...pageKeys.page(pageId), 'redacted-content'],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/content', {
          params: { path: { page_id: pageId } },
          signal,
        }),
      ),
    refetchInterval: REFRESH_MS,
    // Recheck permissions before showing a snapshot on each visit.
    staleTime: 0,
    gcTime: 0,
  })
  const restored =
    snapshot.isFetchedAfterMount && snapshot.isSuccess && !snapshot.data.snapshot_only
  useEffect(() => {
    if (restored) onRestored()
  }, [restored, onRestored])
  useEffect(() => () => onContentChange(false), [onContentChange])
  if (snapshot.isError) return <LoadError error={snapshot.error} onRetry={snapshot.refetch} />
  if (!snapshot.isFetchedAfterMount || !snapshot.data?.snapshot_only) return <EditorSkeleton />
  return (
    <Suspense fallback={<EditorSkeleton />}>
      <RevisionDocument
        content={snapshot.data.content ?? null}
        text={snapshot.data.text}
        onContentChange={onContentChange}
      />
    </Suspense>
  )
}

function EditorSkeleton() {
  const { t } = useTranslation('pages')
  return (
    <div aria-busy className="grid gap-4 pt-1">
      <span className="sr-only">{t('page.loadingEditor')}</span>
      <Skeleton className="w-full" />
      <Skeleton className="w-11/12" />
      <Skeleton className="w-3/4" />
    </div>
  )
}

function PageSkeleton() {
  const { t } = useTranslation('pages')
  return (
    <div
      aria-busy
      className="mx-auto grid max-w-[calc(var(--measure)+var(--space-16)*2)] gap-4 px-5 pt-6 sm:px-16 sm:pt-12"
    >
      <span className="sr-only">{t('page.loading')}</span>
      <Skeleton className="h-9 w-2/3" />
      <Skeleton className="w-1/3" />
      <Skeleton className="mt-6 w-full" />
      <Skeleton className="w-5/6" />
    </div>
  )
}

/** The page is gone, or out of reach: says so without telling whether it exists. */
/** The page was open and its reader can no longer see it. */
function AccessLost({ projectHref }: { projectHref?: string }) {
  const { t } = useTranslation('pages')
  return (
    <div className="px-5 py-10 sm:px-12">
      <EmptyState
        titleAs="h2"
        title={t('notice.noAccessTitle')}
        description={t('notice.noAccess')}
        actions={
          projectHref ? (
            <Button asChild variant="primary">
              <Link to={projectHref}>{t('gone.back')}</Link>
            </Button>
          ) : undefined
        }
      />
    </div>
  )
}
