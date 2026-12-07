import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, ChevronDown, ChevronRight, Plus } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, projectQuery, queryKeys, useProjectNames, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { GainedRows } from '@/components/AudienceGain'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { normalise } from './shell/registry'

const countKeys = [
  'pages',
  'databases',
  'whiteboards',
  'memory_items',
  'connections',
  'automations',
  'forms',
  'sites',
] as const

const errors = {
  'trash.name_mismatch': 'nameMismatch',
  'project.merge_new_workspace': 'workspace',
  'project.merge_self': 'self',
  'project.merge_site': 'site',
  'project.merge_ingest': 'ingest',
  'project.merge_questions': 'questions',
  'project.merge_personal_connections': 'personalConnections',
  'project.merge_claude_database': 'claudeDatabase',
  'project.merge_claude_receipts': 'claudeReceipts',
  'project.merge_skills': 'skills',
  'project.merge_skills_clearance': 'skillsClearance',
  'project.merge_busy': 'busy',
  'page.tree_forbidden': 'tree',
} as const

type Destination = {
  key: string
  label: string
  icon: Project['icon']
  workspace: Workspace
  destination: Omit<Schemas['ProjectMergeInput'], 'confirm_name'>
}

type DestinationGroup = { workspace: Workspace; choices: Destination[] }

type MergePreview = Schemas['ProjectMergePreview']

const bodyClass = 'min-h-0 overflow-y-auto overscroll-contain px-4 sm:px-5'
const footerButtonClass = 'max-sm:gap-1 max-sm:px-1.5 max-sm:text-xs'

export function ProjectMergeAction({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(false)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>{t('merge.action')}</Button>
      </DialogTrigger>
      {open && <ProjectMergeDialog project={project} />}
    </Dialog>
  )
}

function ProjectMergeDialog({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const workspaceLabel = useWorkspaceLabel()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [targetId, setTargetId] = useState('')
  const [name, setName] = useState('')
  const [filter, setFilter] = useState('')
  const searchInput = useRef<HTMLInputElement>(null)
  const reviewHeading = useRef<HTMLHeadingElement>(null)
  const workspaces = useWorkspaces().filter((item) => isAdminRole(item.role))
  const projectNames = useProjectNames()
  const projects = useQueries({
    queries: workspaces.map((item) => ({ ...projectQuery(item.id), select: projectNames })),
  })
  const groups = workspaces.map((item, index) => {
    const choices: Destination[] = (projects[index]?.data ?? [])
      .filter(
        (candidate) =>
          candidate.workspace_id === item.id &&
          candidate.id !== project.id &&
          isAdminRole(candidate.role),
      )
      .map((candidate) => ({
        key: candidate.id,
        label: candidate.name,
        icon: candidate.icon,
        workspace: item,
        destination: { target_project_id: candidate.id },
      }))
    if (item.id !== workspace.id) {
      choices.push({
        key: `new:${item.id}`,
        label: t('merge.asNew', { workspace: workspaceLabel(item) }),
        icon: null,
        workspace: item,
        destination: { target_workspace_id: item.id },
      })
    }
    return { workspace: item, choices }
  })
  const targets = groups.flatMap((group) => group.choices)
  const target = targets.find((item) => item.key === targetId)
  const asNew = Boolean(target?.destination.target_workspace_id)
  const reviewing = target !== undefined
  const loadingProjects = projects.some((query) => query.isPending)
  const path = { project_id: project.id }
  const preview = useQuery({
    queryKey: ['project-merge-preview', project.id, targetId],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/merge-into/preview', {
          params: { path, query: target?.destination ?? {} },
          signal,
        }),
      ),
    enabled: target !== undefined,
    retry: false,
  })
  const merge = useMutation({
    mutationFn: (destination: Destination) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/merge-into', {
          params: { path },
          body: { ...destination.destination, confirm_name: name },
        }),
      ),
    onSuccess: async (result, destination) => {
      if (!result.container_page_id) {
        await queryClient.invalidateQueries({
          queryKey: queryKeys.projects(destination.workspace.id),
        })
      }
      const { slug } = destination.workspace
      void navigate(
        result.container_page_id
          ? pagePaths.page(slug, result.target_project_slug, result.container_page_id)
          : paths.project(slug, result.target_project_slug),
        { replace: true },
      )
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] !== 'project-merge-preview',
      })
    },
  })
  const pending = merge.isPending
  const error = merge.error ?? preview.error ?? projects.find((query) => query.error)?.error
  const apiError = isApiError(error) ? error : undefined
  const commitBlockers = apiError?.params?.blockers
  const blockers = Array.isArray(commitBlockers)
    ? (commitBlockers as Schemas['Blocker'][])
    : (preview.data?.blockers ?? [])
  const reviewData = preview.isError ? undefined : preview.data
  const showConfirmation = reviewData && blockers.length === 0
  const canMerge =
    target &&
    preview.isSuccess &&
    !preview.isFetching &&
    blockers.length === 0 &&
    name === preview.data.source_name
  const code = apiError?.code ? errors[apiError.code as keyof typeof errors] : undefined
  const { count, kind, level_rank: level } = apiError?.params ?? {}
  const translation =
    code === 'claudeDatabase' && (kind === 'diary' || kind === 'tasks')
      ? (`claudeDatabase_${kind}` as const)
      : code
  const number = new Intl.NumberFormat(i18n.language)
  const errorText =
    error && apiError?.code !== 'project.merge_blocked'
      ? translation
        ? t(`merge.errors.${translation}`, {
            count: typeof count === 'number' ? count : undefined,
            level: typeof level === 'number' ? number.format(level) : undefined,
          })
        : errorMessage(error)
      : undefined

  useEffect(() => {
    const stepFocus = reviewing ? reviewHeading.current : searchInput.current
    stepFocus?.focus({ preventScroll: true })
  }, [reviewing])

  function submit(event: FormEvent) {
    event.preventDefault()
    if (canMerge && !pending) merge.mutate(target)
  }

  return (
    <DialogContent
      className="w-xl [--glass-sheen:none]"
      onOpenAutoFocus={(event) => {
        event.preventDefault()
        searchInput.current?.focus()
      }}
      onEscapeKeyDown={(event) => pending && event.preventDefault()}
      onInteractOutside={(event) => pending && event.preventDefault()}
    >
      <form onSubmit={submit} className="flex max-h-[calc(100dvh-2rem)] flex-col">
        <DialogHeader
          title={t('merge.action')}
          closable={!pending}
          className="shrink-0 px-4 sm:px-5"
        />
        {target ? (
          <DialogBody key="review" className={cn(bodyClass, 'space-y-4 text-sm')}>
            <h3 ref={reviewHeading} tabIndex={-1} className="font-semibold text-fg outline-none">
              {t('merge.review')}
            </h3>
            <MoveRoute project={project} sourceWorkspace={workspace} target={target} />
            <DialogDescription className="wrap-anywhere">
              {t(asNew ? 'merge.descriptionNew' : 'merge.description', {
                name: preview.data?.source_name ?? project.name,
                destination: asNew ? workspaceLabel(target.workspace) : target.label,
              })}
            </DialogDescription>
            {blockers.length > 0 ? <MoveBlockers blockers={blockers} /> : null}
            {errorText && (!merge.error || !showConfirmation) ? (
              <FormAlert>{errorText}</FormAlert>
            ) : null}
            {preview.isFetching && !preview.data ? (
              <MergeSkeleton label={t('merge.loadingPreview')} />
            ) : null}
            {reviewData ? (
              <>
                <MoveCounts counts={reviewData.counts} />
                <MoveAccess
                  data={reviewData}
                  workspaceId={target.workspace.id}
                  crossWorkspace={target.workspace.id !== workspace.id}
                  blocked={blockers.length > 0}
                />
                {showConfirmation ? (
                  <div className="space-y-2 border-t border-border pt-4">
                    <FormField
                      label={t('merge.confirmName', { name: reviewData.source_name })}
                      className="text-fg wrap-anywhere"
                    >
                      <Input
                        value={name}
                        disabled={pending}
                        onChange={(event) => setName(event.target.value)}
                        autoComplete="off"
                        spellCheck={false}
                      />
                    </FormField>
                    {errorText && merge.error ? <FormAlert>{errorText}</FormAlert> : null}
                  </div>
                ) : null}
              </>
            ) : null}
          </DialogBody>
        ) : (
          <DestinationPicker
            groups={groups}
            currentWorkspaceId={workspace.id}
            loading={loadingProjects}
            error={errorText}
            inputRef={searchInput}
            filter={filter}
            onFilter={setFilter}
            onSelect={(item) => setTargetId(item.key)}
          />
        )}
        <DialogFooter className="shrink-0 gap-1 px-4 sm:gap-2 sm:px-5">
          {target ? (
            <Button
              variant="ghost"
              className={cn('me-auto', footerButtonClass)}
              disabled={pending}
              onClick={() => {
                setTargetId('')
                setName('')
                merge.reset()
              }}
            >
              <ArrowLeft aria-hidden className={cn(iconSm, 'max-sm:hidden')} />
              {t('merge.back')}
            </Button>
          ) : null}
          <DialogClose asChild>
            <Button disabled={pending} className={footerButtonClass}>
              {t('project.cancel')}
            </Button>
          </DialogClose>
          {target ? (
            <Button
              type="submit"
              variant="destructive"
              disabled={!canMerge}
              loading={pending}
              className={footerButtonClass}
            >
              {t('merge.submit')}
            </Button>
          ) : null}
        </DialogFooter>
      </form>
    </DialogContent>
  )
}

function DestinationPicker({
  groups,
  currentWorkspaceId,
  loading,
  error,
  inputRef,
  filter,
  onFilter,
  onSelect,
}: {
  groups: DestinationGroup[]
  currentWorkspaceId: string
  loading: boolean
  error: string | undefined
  inputRef: RefObject<HTMLInputElement | null>
  filter: string
  onFilter: (value: string) => void
  onSelect: (item: Destination) => void
}) {
  const { t } = useTranslation('settings')
  const workspaceLabel = useWorkspaceLabel()
  const listId = useId()
  const [activeKey, setActiveKey] = useState<string>()
  const query = normalise(filter).trim()
  const words = query.split(/\s+/)
  const visibleGroups = groups
    .map(({ workspace, choices }) => ({
      workspace,
      choices: choices.filter((item) => {
        const searchable = normalise(`${item.label} ${workspaceLabel(workspace)}`)
        return words.every((word) => searchable.includes(word))
      }),
    }))
    .filter((group) => group.choices.length > 0)
    .sort(
      (a, b) =>
        Number(b.workspace.id === currentWorkspaceId) -
        Number(a.workspace.id === currentWorkspaceId),
    )
  const choices = visibleGroups.flatMap((group) => group.choices)
  const active = Math.max(
    0,
    choices.findIndex((item) => item.key === activeKey),
  )
  const optionId = (key: string) => `${listId}-${key}`

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Enter') {
      event.preventDefault()
      const item = choices[active]
      if (item) onSelect(item)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const offset = event.key === 'ArrowDown' ? 1 : -1
      const next = choices[Math.max(0, Math.min(choices.length - 1, active + offset))]
      if (next) {
        setActiveKey(next.key)
        document.getElementById(optionId(next.key))?.scrollIntoView?.({ block: 'nearest' })
      }
    }
  }

  return (
    <>
      <div className="shrink-0 space-y-2 px-4 pt-3 sm:px-5">
        <h3 className="text-sm font-semibold text-fg">{t('merge.destination')}</h3>
        <DialogDescription className="sr-only">{t('merge.intro')}</DialogDescription>
        <SearchField
          ref={inputRef}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded
          aria-controls={listId}
          aria-activedescendant={choices[active] ? optionId(choices[active].key) : undefined}
          label={t('merge.search')}
          placeholder={t('merge.search')}
          value={filter}
          onValueChange={(value) => {
            onFilter(value)
            setActiveKey(undefined)
            inputRef.current?.focus({ preventScroll: true })
          }}
          onKeyDown={onKeyDown}
          autoComplete="off"
        />
      </div>
      <DialogBody className={cn(bodyClass, 'text-sm')}>
        {error ? <FormAlert>{error}</FormAlert> : null}
        <div id={listId} role="listbox" aria-label={t('merge.destination')} className="space-y-2">
          {visibleGroups.map(({ workspace, choices: items }) => {
            const groupId = `${listId}-group-${workspace.id}`
            return (
              <div key={workspace.id} role="group" aria-labelledby={groupId}>
                <div
                  id={groupId}
                  className="flex items-center gap-2 px-2 py-1.5 text-xs font-semibold wrap-anywhere text-fg-muted"
                >
                  <WorkspaceMark workspace={workspace} />
                  {workspaceLabel(workspace)}
                </div>
                {items.map((item) => {
                  const selected = choices[active]?.key === item.key
                  const asNew = Boolean(item.destination.target_workspace_id)
                  return (
                    <div
                      key={item.key}
                      id={optionId(item.key)}
                      role="option"
                      aria-selected={selected}
                      onMouseDown={(event) => event.preventDefault()}
                      onMouseMove={() => setActiveKey(item.key)}
                      onClick={() => onSelect(item)}
                      className={cn(
                        'flex min-h-10 cursor-pointer items-center gap-2 rounded-sm border border-transparent px-2 py-1.5 wrap-anywhere text-fg',
                        asNew && 'font-medium text-secondary-text',
                        selected && 'border-border bg-subtle shadow-control',
                      )}
                    >
                      <DestinationMark name={item.label} icon={item.icon} asNew={asNew} />
                      <span className="min-w-0 flex-1">{item.label}</span>
                      <ChevronRight aria-hidden className={cn(iconSm, 'shrink-0 text-fg-muted')} />
                    </div>
                  )
                })}
              </div>
            )
          })}
        </div>
        {loading ? <MergeSkeleton label={t('merge.loadingProjects')} /> : null}
        {!loading && !error && choices.length === 0 ? (
          <p role="status" className="py-2">
            {t(query ? 'merge.noMatches' : 'merge.noTargets')}
          </p>
        ) : null}
      </DialogBody>
    </>
  )
}

function DestinationMark({
  name,
  icon,
  asNew,
}: {
  name: string
  icon: Project['icon']
  asNew?: boolean
}) {
  return asNew ? (
    <span className="grid size-6 shrink-0 place-items-center rounded-sm border border-dashed border-border-control text-secondary-text">
      <Plus aria-hidden className={iconSm} />
    </span>
  ) : (
    <Avatar name={name} icon={icon} shape="square" size="md" decorative />
  )
}

function MergeSkeleton({ label }: { label: string }) {
  return (
    <div role="status" className="space-y-2">
      <span className="sr-only">{label}</span>
      <Skeleton className="h-8 w-full after:hidden" />
      <Skeleton className="h-8 w-full after:hidden" />
      <Skeleton className="h-8 w-full after:hidden" />
    </div>
  )
}

function MoveRoute({
  project,
  sourceWorkspace,
  target,
}: {
  project: Project
  sourceWorkspace: Workspace
  target: Destination
}) {
  const { t } = useTranslation('settings')
  const workspaceLabel = useWorkspaceLabel()
  const asNew = Boolean(target.destination.target_workspace_id)
  const steps = [
    { label: t('merge.from'), name: project.name, icon: project.icon, workspace: sourceWorkspace },
    {
      label: t('merge.to'),
      name: target.label,
      icon: target.icon,
      workspace: target.workspace,
      asNew,
    },
  ]

  return (
    <div className="grid grid-cols-1 items-start gap-2 rounded-md border border-border bg-subtle p-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] sm:gap-3">
      {steps.map((step, index) => (
        <div
          key={step.label}
          className={cn(
            'min-w-0 space-y-1',
            index === 1 && 'row-start-3 sm:col-start-3 sm:row-start-1',
          )}
        >
          <div className="text-xs font-medium text-fg-muted">{step.label}</div>
          <div className="flex items-start gap-2">
            <DestinationMark name={step.name} icon={step.icon} asNew={step.asNew} />
            <div className="min-w-0 wrap-anywhere">
              <div className="font-semibold text-fg">{step.name}</div>
              {!step.asNew ? (
                <div className="text-xs text-fg-muted">{workspaceLabel(step.workspace)}</div>
              ) : null}
            </div>
          </div>
        </div>
      ))}
      <ArrowRight
        aria-hidden
        className={cn(
          iconSm,
          'row-start-2 self-center text-fg-muted max-sm:ms-1 max-sm:rotate-90 sm:col-start-2 sm:row-start-1',
        )}
      />
    </div>
  )
}

function MoveBlockers({ blockers }: { blockers: Schemas['Blocker'][] }) {
  const { t, i18n } = useTranslation('settings')
  const list = new Intl.ListFormat(i18n.language)
  return (
    <FormAlert>
      <h4 className="font-semibold">{t('merge.blockersTitle')}</h4>
      <ul className="mt-1 list-disc space-y-1 ps-4">
        {blockers.map((blocker, index) => {
          const issue = t(`merge.blockers.${blocker.code}`, {
            count: blocker.count ?? undefined,
            defaultValue: t('merge.blockers.unknown'),
          })
          return (
            <li key={`${blocker.code}:${blocker.rank ?? index}`}>
              {blocker.names?.length
                ? t('merge.blockerDetails', { issue, names: list.format(blocker.names) })
                : issue}
            </li>
          )
        })}
      </ul>
    </FormAlert>
  )
}

function MoveCounts({ counts }: { counts: MergePreview['counts'] }) {
  const { t, i18n } = useTranslation('settings')
  const number = new Intl.NumberFormat(i18n.language)
  const moving = countKeys.filter((key) => counts[key] > 0)
  if (moving.length === 0) return null

  return (
    <section className="space-y-2 border-t border-border pt-4">
      <h4 className="font-semibold text-fg">{t('merge.countsTitle')}</h4>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1">
        {moving.map((key) => (
          <div key={key} className="flex min-w-0 items-baseline justify-between gap-2">
            <dt className="min-w-0 wrap-anywhere first-letter:uppercase">
              {t(`merge.counts.${key}`, { count: counts[key] })}
            </dt>
            <dd className="font-semibold text-fg tabular-nums">{number.format(counts[key])}</dd>
          </div>
        ))}
      </dl>
      {counts.sites > 0 ? <p>{t('merge.siteReview')}</p> : null}
    </section>
  )
}

const visibleGainRows = 3
const levelTagClass =
  'h-auto min-h-5 max-w-full py-0.5 whitespace-normal [&_[data-level-label]]:wrap-anywhere'

function MoveAccess({
  data,
  workspaceId,
  crossWorkspace,
  blocked,
}: {
  data: MergePreview
  workspaceId: string
  crossWorkspace: boolean
  blocked: boolean
}) {
  const { t, i18n } = useTranslation('settings')
  const gainId = useId()
  const [expanded, setExpanded] = useState(false)
  const mappings =
    data.level_mapping?.filter(
      (level) => level.source_rank !== level.target_rank || level.source_name !== level.target_name,
    ) ?? []
  const people = crossWorkspace ? (data.people_not_in_destination ?? []) : []
  if (blocked && people.length === 0 && mappings.length === 0) return null

  return (
    <section className="space-y-2 border-t border-border pt-4">
      <h4 className="font-semibold text-fg">{t('merge.access')}</h4>
      {!blocked ? (
        <div aria-live="polite" className="space-y-2">
          <p>{t('merge.gain', { count: data.gained_total })}</p>
          <div id={gainId}>
            <GainedRows
              workspaceId={workspaceId}
              gained={expanded ? data.gained_access : data.gained_access.slice(0, visibleGainRows)}
              className="[&_li]:wrap-anywhere"
            />
          </div>
          {data.gained_access.length > visibleGainRows ? (
            <Button
              variant="ghost"
              size="xs"
              aria-expanded={expanded}
              aria-controls={gainId}
              onClick={() => setExpanded(!expanded)}
            >
              <ChevronDown aria-hidden className={cn(iconSm, expanded && 'rotate-180')} />
              {t(expanded ? 'merge.showLessAccess' : 'merge.showAllAccess')}
            </Button>
          ) : null}
        </div>
      ) : null}
      {people.length > 0 ? (
        <div className="space-y-1 wrap-anywhere">
          <h5 className="font-medium text-fg">
            {t('merge.people', { count: data.people_not_in_destination_count })}
          </h5>
          <p>{new Intl.ListFormat(i18n.language).format(people.map((person) => person.name))}</p>
        </div>
      ) : null}
      {mappings.length > 0 ? (
        <div className="space-y-1">
          <h5 className="font-medium text-fg">{t('merge.levels')}</h5>
          <ul className="space-y-1">
            {mappings.map((level) => (
              <li
                key={level.source_rank}
                className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-2 sm:w-fit"
              >
                <LevelTag
                  level={{ rank: level.source_rank, name: level.source_name }}
                  className={cn(levelTagClass, 'justify-self-end')}
                />
                <ArrowRight aria-hidden className={cn(iconSm, 'text-fg-muted')} />
                {level.target_rank !== null && level.target_name !== null ? (
                  <LevelTag
                    level={{ rank: level.target_rank, name: level.target_name }}
                    className={cn(levelTagClass, 'justify-self-start')}
                  />
                ) : (
                  <Badge
                    tone="warning"
                    className="h-auto min-h-5 justify-self-start py-0.5 whitespace-normal"
                  >
                    {t('merge.missingLevel')}
                  </Badge>
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}
