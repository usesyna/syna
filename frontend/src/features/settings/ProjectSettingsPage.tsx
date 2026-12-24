import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Lock, UserPlus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, queryKeys, useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { GainedRows } from '@/components/AudienceGain'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedItem, StackedList } from '@/components/StackedList'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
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
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { AgentGuideSection } from './AgentGuideSection'
import { IconField } from './IconField'
import { ProjectPageDisplay } from './PageDisplaySettings'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { visibilityChange } from './access'
import { pageKeys } from '@/features/pages/api'
import { ExportSection } from '@/features/exports/ExportSection'
import { ProjectTemplatesSection } from '@/features/projects/ProjectTemplates'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { settingsKeys, useAccess, useProjectMembers } from './api'
import type { ProjectMember } from './api'
import { ProjectMergeAction } from './ProjectMergeDialog'
import { ProjectTrashSection } from './trash/DeleteTenancy'

type Visibility = Schemas['ProjectVisibility']
type VisibilityChange = Schemas['ProjectVisibilityChange']
type ReviewMode = Schemas['FactReviewMode']
type VerificationDays = NonNullable<Schemas['ProjectUpdate']['verification_days']>
const VERIFICATION_DAYS: VerificationDays[] = [30, 90, 180, 0]
type ProjectRole = 'admin' | 'editor' | 'viewer'

const PROJECT_ROLES: ProjectRole[] = ['admin', 'editor', 'viewer']

/**
 * `p/:project/settings`: the Settings tab of a project, for the people who manage
 * it. Owners and admins of the workspace can always open it.
 */
export function ProjectSettingsPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  useScopedTitle(t('project.settings'))

  if (!isAdminRole(project.role)) {
    return (
      <div className="px-4 pt-8 pb-16 sm:px-8">
        <EmptyState
          icon={Lock}
          titleAs="h2"
          title={t('project.forbiddenTitle')}
          description={t('project.forbiddenBody')}
        />
      </div>
    )
  }

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-200">
        <p className="mb-8 max-w-(--measure) text-fg-muted">
          {t(workspace.kind === 'personal' ? 'project.personalLead' : 'project.lead')}
        </p>
        <ProjectSettingsBody project={project} />
      </div>
    </div>
  )
}

/** What the people who manage a project change in it: its settings, members and export. */
export function ProjectSettingsBody({ project }: { project: Project }) {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const personal = workspace.kind === 'personal'
  return (
    <>
      <SettingsForm key={project.id} project={project} />
      {isAdminRole(workspace.role) && (
        <DefaultProjectSection key={`default-${project.id}`} project={project} />
      )}
      {isAdminRole(workspace.role) && (
        <ProjectTemplatesSection key={`templates-${project.id}`} project={project} />
      )}
      <ProjectPageDisplay workspace={workspace} project={project} editable />
      <AgentGuideSection
        key={`guide-${project.id}`}
        scope={{ kind: 'project', projectId: project.id }}
        editable
      />
      {personal ? (
        <div className="mt-6 flex flex-wrap gap-2">
          <Button asChild>
            <Link to={paths.projectTab(workspace.slug, project.slug, 'sources')}>
              {t('tabs.sources')}
            </Link>
          </Button>
          <Button asChild>
            <Link to={paths.projectTab(workspace.slug, project.slug, 'automations')}>
              {t('tabs.automations')}
            </Link>
          </Button>
        </div>
      ) : (
        <ProjectMembers project={project} />
      )}
      <ExportSection workspaceId={project.workspace_id} project={project} />
      <ProjectTrashSection key={`trash-${project.id}`} project={project}>
        {isAdminRole(project.role) && <ProjectMergeAction project={project} />}
      </ProjectTrashSection>
    </>
  )
}

function DefaultProjectSection({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const makeDefault = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/make-default', {
          params: { path: { project_id: project.id } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries()
      notify({ title: t('project.defaultSaved') })
    },
  })
  return (
    <section className="mt-8 grid gap-3 border-t border-border pt-6">
      <h2 className="font-display text-xl font-semibold tracking-heading">
        {t('project.defaultTitle')}
      </h2>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-fg-muted">
          {t(project.is_default ? 'project.currentDefault' : 'project.defaultHelp')}
        </p>
        {!project.is_default && !project.archived && (
          <Button loading={makeDefault.isPending} onClick={() => makeDefault.mutate()}>
            {t('project.makeDefault')}
          </Button>
        )}
      </div>
      {makeDefault.error && <FormAlert>{errorMessage(makeDefault.error)}</FormAlert>}
    </section>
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
  const canChangeVisibility = workspace.kind !== 'personal'
  const access = useAccess(workspace.id, canChangeVisibility)
  const members = useProjectMembers(canChangeVisibility ? project.id : undefined)
  const [name, setName] = useState(project.name)
  const [icon, setIcon] = useState<string | null>(project.icon ?? null)
  const [visibility, setVisibility] = useState<Visibility>(project.visibility)
  const [level, setLevel] = useState(project.default_level_rank)
  const [review, setReview] = useState<ReviewMode>(project.fact_review_mode)
  const currentDays = project.verification_days ?? 90
  const currentReset = project.verification_reset_on_edit ?? false
  const [verificationDays, setVerificationDays] = useState<VerificationDays>(currentDays)
  const [resetVerification, setResetVerification] = useState(currentReset)
  const [confirming, setConfirming] = useState(false)
  // Opening a private project to the workspace: who gains access, as the server counts it.
  const [widening, setWidening] = useState<VisibilityChange | null>(null)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  // Nobody assigns a level above their own clearance.
  const allowed = (levels.data ?? []).filter((item) => item.rank <= workspace.clearance_rank)
  const visibilityChanged = canChangeVisibility && visibility !== project.visibility
  const changed =
    trimmed !== project.name ||
    icon !== (project.icon ?? null) ||
    visibilityChanged ||
    level !== project.default_level_rank ||
    review !== project.fact_review_mode ||
    verificationDays !== currentDays ||
    resetVerification !== currentReset

  const opening = visibilityChanged && visibility === 'workspace'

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
          body: {
            name: trimmed !== project.name ? trimmed : undefined,
            icon: icon !== (project.icon ?? null) ? icon : undefined,
            visibility: visibilityChanged ? visibility : undefined,
            default_level_rank: level !== project.default_level_rank ? level : undefined,
            fact_review_mode: review !== project.fact_review_mode ? review : undefined,
            verification_days: verificationDays !== currentDays ? verificationDays : undefined,
            verification_reset_on_edit:
              resetVerification !== currentReset ? resetVerification : undefined,
            // Widening is sent only after its audience was shown and confirmed.
            confirm_widening: opening && confirming ? true : undefined,
          },
        }),
      ),
    onSuccess: async () => {
      setConfirming(false)
      setWidening(null)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.projects(workspace.id) }),
        (verificationDays !== currentDays || resetVerification !== currentReset) &&
          queryClient.invalidateQueries({ queryKey: pageKeys.all }),
        canChangeVisibility &&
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
    visibilityChanged && access.data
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
    else if (visibilityChanged) setConfirming(true)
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
        <IconField value={icon} onChange={setIcon} help={t('project.iconHelp')} />
        {canChangeVisibility ? (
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
        ) : null}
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
        <FormField label={t('project.verificationInterval')} help={t('project.verificationHelp')}>
          <Select
            value={verificationDays}
            onChange={(event) =>
              setVerificationDays(Number(event.target.value) as VerificationDays)
            }
          >
            {VERIFICATION_DAYS.map((days) => (
              <option key={days} value={days}>
                {days
                  ? t('project.verificationDays', { count: days })
                  : t('project.verificationNever')}
              </option>
            ))}
          </Select>
        </FormField>
        <Switch
          label={t('project.verificationReset')}
          checked={resetVerification}
          onCheckedChange={setResetVerification}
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
  const workspace = useCurrentWorkspace()
  if (!change) return <p>{t('project.audienceUnknown')}</p>
  return (
    <>
      <p className="font-medium text-fg">{t('project.gain', { count: change.gained_total })}</p>
      <GainedRows workspaceId={workspace.id} gained={change.gained_access} />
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
                      <Avatar name={member.name} userId={member.user_id} decorative />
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
