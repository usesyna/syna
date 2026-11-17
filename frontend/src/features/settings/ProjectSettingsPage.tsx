import { useMutation, useQueryClient } from '@tanstack/react-query'
import { UserPlus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useLevels, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedItem, StackedList } from '@/components/StackedList'
import { Avatar } from '@/components/ui/Avatar'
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
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { visibilityChange } from './access'
import { ExportSection } from '@/features/exports/ExportSection'
import { settingsKeys, useAccess, useProjectMembers } from './api'
import type { ProjectMember } from './api'
import { SettingsPage } from './SettingsPage'

type Visibility = Schemas['ProjectVisibility']
type VisibilityChange = Schemas['ProjectVisibilityChange']
type ReviewMode = Schemas['FactReviewMode']
type ProjectRole = 'admin' | 'editor' | 'viewer'

const PROJECT_ROLES: ProjectRole[] = ['admin', 'editor', 'viewer']

export function ProjectSettingsPage() {
  const { t } = useTranslation('settings')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)

  if (projects.isPending) {
    return (
      <SettingsPage title={t('projects.title')}>
        <ListLoading rows={4} />
      </SettingsPage>
    )
  }
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />

  return (
    <SettingsPage
      title={project.name}
      crumbs={[t('projects.title')]}
      lead={t('project.lead')}
      actions={
        <Button asChild>
          <Link to={paths.project(workspace.slug, project.slug)}>{t('project.open')}</Link>
        </Button>
      }
    >
      <SettingsForm key={project.id} project={project} />
      <ProjectMembers project={project} />
      <ExportSection workspaceId={project.workspace_id} project={project} />
    </SettingsPage>
  )
}

function SettingsForm({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const queryClient = useQueryClient()
  const notify = useToast()
  const levels = useLevels(workspace.id)
  const access = useAccess(workspace.id)
  const members = useProjectMembers(project.id)
  const [name, setName] = useState(project.name)
  const [visibility, setVisibility] = useState<Visibility>(project.visibility)
  const [level, setLevel] = useState(project.default_level_rank)
  const [review, setReview] = useState<ReviewMode>(project.fact_review_mode)
  const [confirming, setConfirming] = useState(false)
  // Opening a private project to the workspace: who gains access, as the server counts it.
  const [widening, setWidening] = useState<VisibilityChange | null>(null)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  // Nobody assigns a level above their own clearance.
  const allowed = (levels.data ?? []).filter((item) => item.rank <= workspace.clearance_rank)
  const changed =
    trimmed !== project.name ||
    visibility !== project.visibility ||
    level !== project.default_level_rank ||
    review !== project.fact_review_mode

  const body = (extra: { dry_run?: boolean; confirm_widening?: boolean } = {}) => ({
    name: trimmed !== project.name ? trimmed : undefined,
    visibility: visibility !== project.visibility ? visibility : undefined,
    default_level_rank: level !== project.default_level_rank ? level : undefined,
    fact_review_mode: review !== project.fact_review_mode ? review : undefined,
    ...extra,
  })
  const opening = visibility === 'workspace' && project.visibility !== 'workspace'

  const preview = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          body: { visibility: 'workspace', dry_run: true },
        }),
      ),
    onSuccess: (result) => {
      setWidening(result.visibility_change)
      setConfirming(true)
    },
  })

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          // Widening is sent only after its audience was shown and confirmed.
          body: body({ confirm_widening: opening && confirming }),
        }),
      ),
    onSuccess: async () => {
      setConfirming(false)
      setWidening(null)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(workspace.id) }),
      ])
      notify({ title: t('project.saved') })
    },
    onError: (error) => {
      // The server asks for the confirmation: show what it would widen.
      if (isApiError(error, 409) && error.code === 'project.widening_confirmation_required') {
        const change = error.params.visibility_change as VisibilityChange | undefined
        if (change) {
          setWidening(change)
          setConfirming(true)
          save.reset()
        }
      }
    },
  })

  const audience =
    visibility !== project.visibility && access.data
      ? visibilityChange(
          access.data,
          project.id,
          visibility,
          (members.data ?? []).map((member) => member.user_id),
        )
      : null

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!trimmed || !changed) return
    // Who can open the project changes: show who gains or loses access first.
    if (opening) preview.mutate()
    else if (visibility !== project.visibility) setConfirming(true)
    else save.mutate()
  }

  const affected = audience ? [...audience.gain, ...audience.lose] : []

  return (
    <section aria-labelledby="project-settings-title">
      <h2 id="project-settings-title" className="sr-only">
        {t('project.settings')}
      </h2>
      <form onSubmit={submit} noValidate className="grid max-w-130 gap-6">
        {save.isError && !confirming ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
        {preview.isError ? <FormAlert>{errorMessage(preview.error)}</FormAlert> : null}
        <FormField
          label={t('project.name')}
          error={showErrors && !trimmed ? t('project.nameRequired') : undefined}
        >
          <Input
            value={name}
            maxLength={120}
            autoComplete="off"
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <ChoiceList<Visibility>
          legend={t('project.visibility')}
          value={visibility}
          onValueChange={setVisibility}
          choices={[
            {
              value: 'workspace',
              label: t('project.workspace', { workspace: label }),
              description: t('project.workspaceHelp'),
            },
            {
              value: 'private',
              label: t('project.private'),
              description: t('project.privateHelp'),
            },
          ]}
        />
        <FormField label={t('project.level')} help={t('project.levelHelp')}>
          <Select value={level} onChange={(event) => setLevel(Number(event.target.value))}>
            {allowed.map((item) => (
              <option key={item.id} value={item.rank}>
                {levelName(item, tCommon)}
              </option>
            ))}
          </Select>
        </FormField>
        <ChoiceList<ReviewMode>
          legend={t('project.review')}
          help={t('project.reviewHelp')}
          value={review}
          onValueChange={setReview}
          choices={[
            { value: 'auto', label: t('project.auto'), description: t('project.autoHelp') },
            { value: 'queue', label: t('project.queue'), description: t('project.queueHelp') },
          ]}
        />
        <div>
          <Button
            type="submit"
            variant="primary"
            loading={save.isPending || preview.isPending}
            disabled={!changed}
          >
            {t('project.save')}
          </Button>
        </div>
      </form>

      <ConfirmDialog
        open={confirming}
        onOpenChange={(open) => {
          setConfirming(open)
          if (!open) {
            save.reset()
            setWidening(null)
          }
        }}
        title={
          visibility === 'workspace'
            ? t('project.openTitle', { name: project.name })
            : t('project.closeTitle', { name: project.name })
        }
        confirmLabel={
          visibility === 'workspace' ? t('project.openConfirm') : t('project.closeConfirm')
        }
        destructive={visibility === 'private'}
        pending={save.isPending}
        error={save.isError ? save.error : undefined}
        onConfirm={() => save.mutate()}
      >
        {visibility === 'workspace' ? (
          <>
            <WideningAudience change={widening} />
            {/* Admins see the members behind the counts in the access overview too. */}
            {widening?.gained_total && affected.length > 0 ? (
              <p className="text-fg">
                {affected
                  .slice(0, 8)
                  .map((member) => member.name)
                  .join(', ')}
                {affected.length > 8
                  ? ` ${t('project.andMore', { count: affected.length - 8 })}`
                  : ''}
              </p>
            ) : null}
          </>
        ) : (
          <>
            <p>
              {audience === null
                ? t('project.audienceUnknown')
                : t('project.lose', { count: audience.lose.length })}
            </p>
            {affected.length > 0 ? (
              <p className="text-fg">
                {affected
                  .slice(0, 8)
                  .map((member) => member.name)
                  .join(', ')}
                {affected.length > 8
                  ? ` ${t('project.andMore', { count: affected.length - 8 })}`
                  : ''}
              </p>
            ) : null}
          </>
        )}
        <p>{t('project.levelsStill')}</p>
      </ConfirmDialog>
    </section>
  )
}

/** Who gains access when a private project opens to the workspace, by role and clearance. */
function WideningAudience({ change }: { change: VisibilityChange | null }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data ?? []
  if (!change) return <p>{t('project.audienceUnknown')}</p>
  const reach = (rank: number) => {
    const reachable = levels.filter((item) => item.rank <= rank)
    const top = reachable[reachable.length - 1]
    return reachable.length === levels.length || !top
      ? t('project.everyLevel')
      : t('project.upTo', { level: levelName(top, tCommon) })
  }
  return (
    <>
      <p className="font-medium text-fg">{t('project.gain', { count: change.gained_total })}</p>
      {change.gained_access.length ? (
        <ul className="grid gap-1 rounded-md border border-border bg-subtle px-3 py-2 text-sm">
          {change.gained_access.map((group) => (
            <li key={`${group.role}-${group.clearance_rank}`} className="flex items-baseline gap-3">
              <span className="font-medium text-fg">{tCommon(`roles.${group.role}`)}</span>
              <span className="text-fg-muted">{reach(group.clearance_rank)}</span>
              <span className="ml-auto font-semibold text-fg tabular-nums">{group.count}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  )
}

function ProjectMembers({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const members = useProjectMembers(project.id)
  const workspaceMembers = useMembers(workspace.id)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<ProjectMember | null>(null)

  const workspaceRole = (userId: string) =>
    workspaceMembers.data?.find((member) => member.user_id === userId)?.role
  const candidates = (workspaceMembers.data ?? []).filter(
    (member) => !members.data?.some((item) => item.user_id === member.user_id),
  )

  return (
    <section aria-labelledby="project-members-title" className="mt-12">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-(--measure)">
          <h2
            id="project-members-title"
            className="font-display text-xl font-semibold tracking-heading"
          >
            {t('project.members')}
          </h2>
          <p className="mt-1 text-fg-muted">
            {project.visibility === 'private'
              ? t('project.membersPrivate')
              : t('project.membersWorkspace')}
          </p>
        </div>
        <Button onClick={() => setAdding(true)} disabled={!workspaceMembers.data}>
          <UserPlus aria-hidden />
          {t('project.addMember')}
        </Button>
      </div>
      <div className="mt-4">
        {members.isPending ? (
          <ListLoading rows={2} />
        ) : members.isError ? (
          <LoadError error={members.error} onRetry={members.refetch} className="p-0 sm:p-0" />
        ) : members.data.length === 0 ? (
          <EmptyState
            title={t('project.noMembersTitle')}
            description={
              project.visibility === 'private'
                ? t('project.noMembersPrivate')
                : t('project.noMembersWorkspace')
            }
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <StackedList>
            {members.data.map((member) => {
              const controls = (
                <span className="flex flex-wrap items-center gap-2">
                  <ProjectRoleSelect
                    project={project}
                    member={member}
                    workspaceRole={workspaceRole(member.user_id)}
                  />
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t('project.removeLabel', { name: member.name })}
                    onClick={() => setRemoving(member)}
                  >
                    {t('project.remove')}
                  </Button>
                </span>
              )
              return (
                <StackedItem
                  key={member.user_id}
                  title={
                    <span className="flex items-center gap-2.5">
                      <Avatar name={member.name} decorative />
                      <span className="grid leading-snug">
                        <span className="font-medium text-fg">{member.name}</span>
                        <span className="text-xs text-fg-subtle">{member.email}</span>
                      </span>
                    </span>
                  }
                  actions={narrow ? undefined : controls}
                >
                  {narrow ? controls : null}
                </StackedItem>
              )
            })}
          </StackedList>
        )}
      </div>

      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="w-120">
          {adding ? (
            <AddMemberForm
              project={project}
              candidates={candidates}
              onDone={() => setAdding(false)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
      <RemoveMemberDialog project={project} member={removing} onClose={() => setRemoving(null)} />
    </section>
  )
}

function ProjectRoleSelect({
  project,
  member,
  workspaceRole,
}: {
  project: Project
  member: ProjectMember
  workspaceRole: Member['role'] | undefined
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const update = useMutation({
    mutationFn: (role: ProjectRole | null) =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}/members/{user_id}', {
          params: { path: { project_id: project.id, user_id: member.user_id } },
          body: { role },
        }),
      ),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: settingsKeys.projectMembers(project.id) }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(workspace.id) }),
      ])
      notify({ title: t('project.roleSaved', { name: member.name }) })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })
  return (
    <Select
      aria-label={t('project.roleLabel', { name: member.name })}
      value={member.role ?? ''}
      disabled={update.isPending}
      onChange={(event) => update.mutate((event.target.value || null) as ProjectRole | null)}
      className="w-52"
    >
      <option value="">
        {workspaceRole
          ? t('project.sameRole', { role: tCommon(`roles.${workspaceRole}`) })
          : t('project.sameRoleUnknown')}
      </option>
      {PROJECT_ROLES.map((role) => (
        <option key={role} value={role}>
          {tCommon(`roles.${role}`)}
        </option>
      ))}
    </Select>
  )
}

function AddMemberForm({
  project,
  candidates,
  onDone,
}: {
  project: Project
  candidates: Member[]
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [userId, setUserId] = useState(candidates[0]?.user_id ?? '')
  const [role, setRole] = useState<ProjectRole | ''>('')
  const chosen = candidates.find((member) => member.user_id === userId)

  const add = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/members', {
          params: { path: { project_id: project.id } },
          body: { user_id: userId, role: role || null },
        }),
      ),
    onSuccess: async (member) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: settingsKeys.projectMembers(project.id) }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(workspace.id) }),
      ])
      notify({ title: t('project.added', { name: member.name, project: project.name }) })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (userId) add.mutate()
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('project.addTitle', { name: project.name })} />
      <DialogBody className="space-y-5">
        <DialogDescription>
          {project.visibility === 'private' ? t('project.addLeadPrivate') : t('project.addLead')}
        </DialogDescription>
        {add.isError ? <FormAlert>{errorMessage(add.error)}</FormAlert> : null}
        {candidates.length === 0 ? (
          <p>{t('project.everyoneAdded')}</p>
        ) : (
          <>
            <FormField label={t('project.person')}>
              <Select value={userId} onChange={(event) => setUserId(event.target.value)}>
                {candidates.map((member) => (
                  <option key={member.user_id} value={member.user_id}>
                    {member.name} ({member.email})
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('project.role')} help={t('project.roleHelp')}>
              <Select
                value={role}
                onChange={(event) => setRole(event.target.value as ProjectRole | '')}
              >
                <option value="">
                  {chosen
                    ? t('project.sameRole', { role: tCommon(`roles.${chosen.role}`) })
                    : t('project.sameRoleUnknown')}
                </option>
                {PROJECT_ROLES.map((item) => (
                  <option key={item} value={item}>
                    {tCommon(`roles.${item}`)}
                  </option>
                ))}
              </Select>
            </FormField>
          </>
        )}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('project.cancel')}</Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          loading={add.isPending}
          disabled={candidates.length === 0}
        >
          {t('project.addSubmit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function RemoveMemberDialog({
  project,
  member,
  onClose,
}: {
  project: Project
  member: ProjectMember | null
  onClose: () => void
}) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const remove = useMutation({
    mutationFn: (userId: string) =>
      unwrap(
        api.DELETE('/api/v1/projects/{project_id}/members/{user_id}', {
          params: { path: { project_id: project.id, user_id: userId } },
        }),
      ),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: settingsKeys.projectMembers(project.id) }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.access(workspace.id) }),
      ])
      notify({ title: t('project.removed', { name: member?.name ?? '' }) })
      onClose()
    },
  })
  return (
    <ConfirmDialog
      open={member !== null}
      onOpenChange={(open) => {
        if (!open) {
          remove.reset()
          onClose()
        }
      }}
      title={t('project.removeTitle', { name: member?.name ?? '', project: project.name })}
      confirmLabel={t('project.removeConfirm')}
      destructive
      pending={remove.isPending}
      error={remove.isError ? remove.error : undefined}
      onConfirm={() => member && remove.mutate(member.user_id)}
    >
      <p>
        {project.visibility === 'private'
          ? t('project.removePrivate', { name: member?.name ?? '' })
          : t('project.removeWorkspace', { name: member?.name ?? '' })}
      </p>
    </ConfirmDialog>
  )
}
