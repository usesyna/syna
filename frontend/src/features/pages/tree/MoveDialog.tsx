import { ChevronDown, ChevronRight } from 'lucide-react'
import { RadioGroup } from 'radix-ui'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import type { Schemas } from '@/api/client'
import { MoveAudience } from '@/components/AudienceGain'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { sitePath, useProjectSite } from '@/features/sites/api'
import { previewWhiteboardMove, useMoveWhiteboard } from '@/features/whiteboards/api'
import {
  isPageNode,
  siteOfflineOf,
  usePageChildren,
  useMovePage,
  useMovePreview,
  wideningOf,
} from '../api'
import type { PageNode } from '../api'
import { PageIcon } from '../PageIcon'
import { canEditIn } from '../roles'

interface Destination {
  projectId: string
  parentId: string | null
  /** How the destination is named in the confirmation. */
  name: string
  /** Level of the parent page; the top level of a project sets none. */
  levelRank: number | null
}

const keyOf = (projectId: string, parentId: string | null) => `${projectId}|${parentId ?? ''}`

interface MoveDialogProps {
  workspace: Workspace
  /** The project the page is in now. */
  project: Project
  page: Pick<PageNode, 'id' | 'title' | 'parent_id' | 'level_rank' | 'has_children'>
  /** A whiteboard moves the same way, but only pages that are not databases hold it. */
  kind?: 'page' | 'whiteboard'
  onClose: () => void
}

/** Choose where a page goes, with the keyboard or the pointer: the accessible way to move. */
export function MoveDialog({ workspace, project, page, kind = 'page', onClose }: MoveDialogProps) {
  const isBoard = kind === 'whiteboard'
  const { t: tPages } = useTranslation('pages')
  const { t } = useTranslation(isBoard ? 'whiteboards' : 'pages')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const movePage = useMovePage()
  const moveBoard = useMoveWhiteboard()
  const move = isBoard ? moveBoard : movePage
  const current = keyOf(project.id, page.parent_id)
  const [choice, setChoice] = useState<Destination | null>(null)
  const title = page.title || t('untitled')

  const targets = (projects.data ?? []).filter(canEditIn)
  const crossing = choice !== null && choice.projectId !== project.id
  const destinationProject = targets.find((entry) => entry.id === choice?.projectId)?.name ?? ''
  const target = choice
    ? {
        projectId: crossing ? choice.projectId : undefined,
        parentId: choice.parentId,
        beforeId: null,
      }
    : null
  const moving = choice !== null && keyOf(choice.projectId, choice.parentId) !== current
  // The dry run says, before anything moves, who gains access across projects and, for a
  // page, whether the published site loses its start page.
  const previewed = moving && (crossing || !isBoard) ? target : null
  const preview = useMovePreview(page.id, previewed, isBoard ? previewWhiteboardMove : undefined)
  // A refusal at the last moment carries the fresh change: it replaces what was shown.
  const refused = wideningOf(move.error)
  const change = refused ?? preview.data?.move_change
  const site = siteOfflineOf(move.error) ?? preview.data?.site_offline
  const raisedTo =
    choice?.levelRank != null && choice.levelRank > page.level_rank && workspace.kind !== 'personal'
      ? levels.data?.find((level) => level.rank === choice.levelRank)
      : undefined

  function submit() {
    if (!choice || !target) return
    // The person read who gains access; a change since then asks again.
    const confirmWidening = Boolean(change?.widening)
    // Said once: by the toast that offers Undo, or here when the move gave no way back.
    const toast = t('move.moved', { title, destination: choice.name })
    const onSuccess = ({ undo_token }: { undo_token?: string | null }) => {
      if (!undo_token) notify({ title: toast })
      onClose()
    }
    if (isBoard)
      moveBoard.mutate({ whiteboardId: page.id, target, confirmWidening, toast }, { onSuccess })
    else
      movePage.mutate(
        {
          pageId: page.id,
          target,
          confirmWidening,
          confirmSiteOffline: Boolean(site),
          toast,
        },
        { onSuccess },
      )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-120 flex-col">
        <DialogHeader title={t('move.title', { title })} />
        {/* The list scrolls on its own, so what a choice brings stays in view below it. */}
        <DialogBody className="flex min-h-0 flex-col gap-4 overflow-hidden">
          <DialogDescription>{t('move.lead')}</DialogDescription>
          {move.isError && refused === null ? (
            <FormAlert>{errorMessage(move.error)}</FormAlert>
          ) : null}
          {projects.isPending ? (
            <Skeleton className="h-24" />
          ) : (
            <RadioGroup.Root
              aria-label={t('move.destination')}
              value={choice ? JSON.stringify(choice) : ''}
              onValueChange={(value) => {
                // A refusal was about the destination left: it says nothing of this one.
                move.reset()
                setChoice(JSON.parse(value) as Destination)
              }}
              className="-mx-1 grid min-h-24 shrink content-start gap-3 overflow-y-auto px-1"
            >
              {targets.map((target) => {
                const top: Destination = {
                  projectId: target.id,
                  parentId: null,
                  name: target.name,
                  levelRank: null,
                }
                return (
                  <div key={target.id} className="grid">
                    <Option
                      destination={top}
                      current={current === keyOf(target.id, null)}
                      depth={0}
                      icon={
                        <Avatar
                          name={target.name}
                          icon={target.icon}
                          size="xs"
                          shape="square"
                          decorative
                        />
                      }
                      label={tPages('move.topLevel', { project: target.name })}
                    />
                    <Choices
                      projectId={target.id}
                      parentId={null}
                      depth={1}
                      excludeId={page.id}
                      current={current}
                      boards={isBoard}
                    />
                  </div>
                )
              })}
            </RadioGroup.Root>
          )}
          <div className="max-h-[45%] shrink-0 space-y-4 overflow-y-auto empty:hidden">
            {crossing ? (
              <MoveAudience
                workspaceId={workspace.id}
                change={change}
                what={tCommon(
                  isBoard
                    ? 'widening.thisBoard'
                    : page.has_children
                      ? 'widening.thesePages'
                      : 'widening.thisPage',
                )}
                loading={preview.isPending}
                error={preview.error}
              />
            ) : null}
            {crossing && !isBoard ? (
              <p className="text-sm text-fg-muted">
                {tPages('move.carries', { project: destinationProject })}
              </p>
            ) : null}
            {crossing ? <FilesStaying workspaceId={workspace.id} change={change} /> : null}
            <SiteGoingOffline projectId={project.id} site={site} />
            {raisedTo ? (
              <Callout tone="warning">
                {t('move.raised', { level: levelName(raisedTo, tCommon) })}
              </Callout>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('move.cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            onClick={submit}
            loading={move.isPending}
            disabled={
              !choice ||
              keyOf(choice.projectId, choice.parentId) === current ||
              (previewed !== null && preview.isPending)
            }
          >
            {change?.widening ? tCommon('widening.confirmMove') : t('move.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/**
 * How many files the pages show stay in the project they leave, and why, when there are any:
 * each group with its own reason. Never their names: the mover may not be able to open some
 * of them.
 */
export function FilesStaying({
  workspaceId,
  change,
}: {
  workspaceId: string
  change: Schemas['ContentMoveChange'] | null | undefined
}) {
  const { t } = useTranslation('pages')
  const projects = useProjects(workspaceId)
  const files = change?.files_staying ?? []
  if (!change || files.length === 0) return null
  const project = projects.data?.find((entry) => entry.id === change.from_project_id)?.name ?? ''
  const widening = files.filter((file) => file.reason === 'widening').length
  const used = files.length - widening
  return (
    <Callout tone="warning">
      {[
        used ? t('move.filesStayUsed', { count: used, project }) : null,
        widening ? t('move.filesStayWidening', { count: widening, project }) : null,
        t('move.filesStayAccess', { count: files.length, project }),
      ]
        .filter(Boolean)
        .join(' ')}
    </Callout>
  )
}

/**
 * The site of the project left behind goes offline when its start page moves, or stays so when
 * it already is (its publication was not confirmed again after an earlier change).
 */
export function SiteGoingOffline({
  projectId,
  site,
}: {
  projectId: string
  site: string | null | undefined
}) {
  const { t } = useTranslation('pages')
  const state = useProjectSite(site ? projectId : undefined)
  if (!site) return null
  // Until the state of the site is known, the wording claims neither that it is live nor offline.
  const wording =
    state.data === undefined
      ? 'move.siteOfflineUnknown'
      : state.data.published_at === null
        ? 'move.siteAlreadyOffline'
        : 'move.siteOffline'
  return <Callout tone="warning">{t(wording, { path: sitePath(site) })}</Callout>
}

function Choices({
  projectId,
  parentId,
  depth,
  excludeId,
  current,
  boards = false,
}: {
  projectId: string
  parentId: string | null
  depth: number
  excludeId: string
  current: string
  /** Choosing for a whiteboard: databases don't hold one. */
  boards?: boolean
}) {
  const { t } = useTranslation('pages')
  const children = usePageChildren(projectId, parentId)
  if (children.isPending) return <Skeleton className="my-1 ml-8 w-1/2" />
  if (children.isError) {
    return <p className="ml-8 text-xs text-danger-text">{t('tree.loadFailed')}</p>
  }
  return children.data
    .filter(isPageNode)
    .filter((page) => page.id !== excludeId && !(boards && page.kind === 'database'))
    .map((page) => {
      const name = page.title || t('untitled')
      return (
        <ChoiceRow
          key={page.id}
          page={page}
          name={name}
          projectId={projectId}
          depth={depth}
          excludeId={excludeId}
          current={current}
          boards={boards}
        />
      )
    })
}

function ChoiceRow({
  page,
  name,
  projectId,
  depth,
  excludeId,
  current,
  boards,
}: {
  page: PageNode
  name: string
  projectId: string
  depth: number
  excludeId: string
  current: string
  boards: boolean
}) {
  const { t } = useTranslation('pages')
  const [open, setOpen] = useState(false)
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <>
      <Option
        destination={{ projectId, parentId: page.id, name, levelRank: page.level_rank }}
        current={current === keyOf(projectId, page.id)}
        depth={depth}
        icon={<PageIcon kind={page.kind} icon={page.icon} className="text-fg-subtle" />}
        label={name}
        toggle={
          page.has_children ? (
            <button
              type="button"
              aria-expanded={open}
              aria-label={t(open ? 'tree.collapse' : 'tree.expand', { name })}
              onClick={() => setOpen(!open)}
              className="grid size-5 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-glass-hover hover:text-fg"
            >
              <Chevron aria-hidden className="size-3.5" />
            </button>
          ) : (
            <span className="size-5 shrink-0" />
          )
        }
      />
      {open ? (
        <Choices
          projectId={projectId}
          parentId={page.id}
          depth={depth + 1}
          excludeId={excludeId}
          current={current}
          boards={boards}
        />
      ) : null}
    </>
  )
}

function Option({
  destination,
  current,
  depth,
  icon,
  label,
  toggle,
}: {
  destination: Destination
  current: boolean
  depth: number
  icon: ReactNode
  label: string
  toggle?: ReactNode
}) {
  const { t } = useTranslation('pages')
  return (
    <div className="flex items-center gap-1" style={{ paddingLeft: depth * 18 }}>
      {toggle ?? (depth > 0 ? <span className="size-5 shrink-0" /> : null)}
      <label
        className={cn(
          'flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-md text-fg',
          'hover:bg-subtle has-data-[state=checked]:bg-secondary-soft has-data-[state=checked]:font-semibold',
        )}
      >
        <RadioGroup.Item
          value={JSON.stringify(destination)}
          className="grid size-4 shrink-0 cursor-pointer place-items-center rounded-full border-[1.5px] border-border-control bg-surface data-[state=checked]:border-secondary"
        >
          <RadioGroup.Indicator className="size-2 rounded-full bg-secondary" />
        </RadioGroup.Item>
        {icon}
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {current ? <span className="text-xs text-fg-subtle">{t('move.current')}</span> : null}
      </label>
    </div>
  )
}
