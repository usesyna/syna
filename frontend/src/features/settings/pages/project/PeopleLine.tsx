import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Project } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { Select } from '@/components/ui/Input'
import { useMembers } from '@/features/people/api'
import { Until } from '@/features/people/Until'
import { useReachWords } from '@/features/people/words'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsKeys, useProjectMembers } from '../../api'
import type { ProjectMember } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'

type ProjectRole = 'admin' | 'editor' | 'viewer'
const ROLES: ProjectRole[] = ['viewer', 'editor', 'admin']

/** Who was added to the project, and what each one does here instead of in the workspace. */
export function PeopleLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const company = useCurrentWorkspace().kind !== 'personal'
  const members = useProjectMembers(company ? project.id : undefined)
  // A server that does not say how they came in only knows who was added by hand.
  const different = members.data?.filter(
    (member) => member.by_hand !== false && member.role !== null,
  ).length
  return (
    <Line
      id="project.people"
      value={
        members.isError
          ? ''
          : different === undefined
            ? undefined
            : different
              ? t('projectPage.people.different', { count: different })
              : t('projectPage.people.same')
      }
    >
      {members.isPending ? (
        <ListLoading rows={2} />
      ) : members.isError ? (
        <LoadError error={members.error} onRetry={members.refetch} className="p-0 sm:p-0" />
      ) : (
        <People project={project} members={members.data} />
      )}
    </Line>
  )
}

function People({ project, members }: { project: Project; members: ProjectMember[] }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const { join } = useReachWords()
  const queryClient = useQueryClient()
  const everyone = useMembers(project.workspace_id)
  const { save, saving } = useSaveLine('project.people')
  const [removing, setRemoving] = useState<ProjectMember | null>(null)
  const workspace = useCurrentWorkspace()
  const isPrivate = project.visibility === 'private'
  const inWorkspace = (userId: string) => everyone.data?.find((member) => member.user_id === userId)

  const change = (run: () => Promise<unknown>) =>
    save(
      async () => {
        await run()
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: settingsKeys.projectMembers(project.id) }),
          queryClient.invalidateQueries({ queryKey: settingsKeys.access(project.workspace_id) }),
        ])
      },
      { keepOpen: true },
    )
  const remove = (member: ProjectMember) =>
    unwrap(
      api.DELETE('/api/v1/projects/{project_id}/members/{user_id}', {
        params: { path: { project_id: project.id, user_id: member.user_id } },
      }),
    )
  // Somebody opens the project only because they are in this list.
  const needsIt = (member: ProjectMember) => isPrivate || !member.all_projects

  const setEnd = (member: ProjectMember, ends_on: string | null) =>
    change(() =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}/members/{user_id}', {
          params: { path: { project_id: project.id, user_id: member.user_id } },
          // Not their role, which somebody may have changed since it was read.
          body: { ends_on },
        }),
      ),
    )

  function setRole(member: ProjectMember, role: ProjectRole | null) {
    void change(() =>
      role === null && !needsIt(member)
        ? // They open the project anyway: without a role of their own, nothing is left to say.
          remove(member)
        : unwrap(
            api.PATCH('/api/v1/projects/{project_id}/members/{user_id}', {
              params: { path: { project_id: project.id, user_id: member.user_id } },
              body: { role },
            }),
          ),
    )
  }

  return (
    <div className="grid gap-3">
      {members.length ? (
        <ul>
          {members.map((member) => {
            const known = inWorkspace(member.user_id)
            const own = known?.role
            return (
              <li
                key={member.user_id}
                className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-border py-2.5 first:border-t-0 first:pt-0.5"
              >
                <Avatar name={member.name} userId={member.user_id} decorative />
                <span className="grid min-w-40 flex-1 leading-snug">
                  <span className="font-[550]">{member.name}</span>
                  {own ? (
                    <span className="text-sm text-fg-muted">
                      {member.role
                        ? t('projectPage.people.both', {
                            workspace: tCommon(`roles.${own}`),
                            here: tCommon(`roles.${member.role}`),
                          })
                        : t('projectPage.people.asWorkspace', { role: tCommon(`roles.${own}`) })}
                    </span>
                  ) : null}
                  {member.groups?.length ? (
                    <span className="text-sm text-fg-muted">
                      {t('projectPage.people.inGroups', { groups: join(member.groups) })}
                    </span>
                  ) : null}
                </span>
                {member.by_hand !== false ? (
                  <>
                    <Until
                      value={member.ends_on}
                      of={member.name}
                      zone={workspace.time_zone}
                      disabled={saving}
                      onChange={(day) => void setEnd(member, day)}
                    />
                    <Select
                      aria-label={t('projectPage.people.can', { name: member.name })}
                      value={member.role ?? ''}
                      disabled={saving}
                      onChange={(event) =>
                        setRole(member, (event.target.value || null) as ProjectRole | null)
                      }
                      className="w-46"
                    >
                      <RoleOptions external={known?.is_external} />
                    </Select>
                  </>
                ) : null}
                {member.by_hand !== false && needsIt(member) ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={saving}
                    aria-label={t('projectPage.people.removeLabel', { name: member.name })}
                    onClick={() => setRemoving(member)}
                  >
                    {t('projectPage.people.remove')}
                  </Button>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      <AddPerson
        candidates={(everyone.data ?? []).filter(
          (member) =>
            member.status === 'active' &&
            member.account_active &&
            // A guest reaches conversations, never a project.
            member.role !== 'guest' &&
            !members.some((item) => item.user_id === member.user_id),
        )}
        saving={saving}
        onAdd={(userId, role) =>
          change(() =>
            unwrap(
              api.POST('/api/v1/projects/{project_id}/members', {
                params: { path: { project_id: project.id } },
                body: { user_id: userId, role },
              }),
            ),
          )
        }
      />
      <Help>{t(isPrivate ? 'projectPage.people.helpPrivate' : 'projectPage.people.helpOpen')}</Help>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null)
        }}
        title={t('projectPage.people.removeTitle', {
          name: removing?.name ?? '',
          project: project.name,
        })}
        confirmLabel={t('projectPage.people.remove')}
        destructive
        onConfirm={() => {
          const member = removing
          setRemoving(null)
          if (member) void change(() => remove(member))
        }}
      >
        <p>
          {t(isPrivate ? 'projectPage.people.removePrivate' : 'projectPage.people.removeLimited')}
        </p>
      </ConfirmDialog>
    </div>
  )
}

/** Who comes from outside does not manage the project. */
function RoleOptions({ external = false }: { external?: boolean }) {
  const { t } = useTranslation('settings')
  return (
    <>
      <option value="">{t('projectPage.people.roles.same')}</option>
      {ROLES.filter((role) => !external || role !== 'admin').map((role) => (
        <option key={role} value={role}>
          {t(`projectPage.people.roles.${role}`)}
        </option>
      ))}
    </>
  )
}

function AddPerson({
  candidates,
  saving,
  onAdd,
}: {
  candidates: { user_id: string; name: string; is_external: boolean }[]
  saving: boolean
  onAdd: (userId: string, role: ProjectRole | null) => Promise<boolean>
}) {
  const { t } = useTranslation('settings')
  const [adding, setAdding] = useState(false)
  const [userId, setUserId] = useState('')
  const [role, setRole] = useState<ProjectRole | ''>('')
  const external = candidates.find((member) => member.user_id === userId)?.is_external
  if (!candidates.length) return null
  if (!adding)
    return (
      <div>
        <Button size="sm" onClick={() => setAdding(true)}>
          {t('projectPage.people.add')}
        </Button>
      </div>
    )
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (userId && (await onAdd(userId, role || null))) {
      setAdding(false)
      setUserId('')
      setRole('')
    }
  }
  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-wrap items-center gap-2">
      <Select
        autoFocus
        aria-label={t('projectPage.people.who')}
        value={userId}
        onChange={(event) => {
          setUserId(event.target.value)
          setRole('')
        }}
        className="w-44"
      >
        <option value="" disabled>
          {t('projectPage.people.who')}
        </option>
        {candidates.map((member) => (
          <option key={member.user_id} value={member.user_id}>
            {member.name}
          </option>
        ))}
      </Select>
      <Select
        aria-label={t('projectPage.people.role')}
        value={role}
        onChange={(event) => setRole(event.target.value as ProjectRole | '')}
        className="w-40"
      >
        <RoleOptions external={external} />
      </Select>
      <Button type="submit" variant="primary" disabled={!userId} loading={saving}>
        {t('projectPage.people.addDo')}
      </Button>
      <Button variant="ghost" onClick={() => setAdding(false)}>
        {t('page.cancel')}
      </Button>
    </form>
  )
}
