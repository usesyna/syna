import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { isAdminRole } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { GainedRows } from '@/components/AudienceGain'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { Skeleton } from '@/components/ui/Skeleton'
import { errorMessage } from '@/api/errors'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { audienceOfProject, isActive, visibilityChange } from '../../access'
import { useAccess, useProjectMembers } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { useSaveProject } from './save'

type Visibility = Schemas['ProjectVisibility']

/** Who opens the project. A change names who gains or loses it, and asks. */
export function VisibilityLine({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('settings')
  const label = useLineName()('project.visibility')
  const workspace = useCurrentWorkspace()
  const name = useWorkspaceLabel()(workspace)
  // Only who manages the workspace reads who opens what.
  const access = useAccess(workspace.id, isAdminRole(workspace.role)).data
  const { save, saving } = useSaveLine('project.visibility')
  const saveProject = useSaveProject(project)
  const [asking, setAsking] = useState<Visibility | null>(null)

  const outside = (access?.members ?? [])
    .filter((member) => isActive(member) && member.role !== 'guest')
    .filter((member) => !member.projects.some((grant) => grant.project_id === project.id))
  const limited = (access?.members ?? [])
    .filter(isActive)
    .filter((member) => !member.all_projects)
    .map((member) => member.name)
  const readers = access ? audienceOfProject(access, project.id)?.readers.length : undefined
  const names = outside.map((member) => member.name)

  const value =
    project.visibility === 'private'
      ? readers === undefined
        ? t('projectPage.visibility.onlyAdded')
        : t('projectPage.visibility.only', { count: readers })
      : // Whoever does not manage the workspace cannot know who is left out.
        !access
        ? t('projectPage.visibility.open')
        : !names.length
          ? t('projectPage.visibility.everyone', { workspace: name })
          : names.length > 3
            ? t('projectPage.visibility.exceptCount', { workspace: name, count: names.length })
            : t('projectPage.visibility.except', {
                workspace: name,
                names: joinNames(names, i18n.language),
              })

  return (
    <Line id="project.visibility" value={value}>
      <Choices<Visibility>
        label={label}
        value={project.visibility}
        disabled={saving}
        onChoose={setAsking}
        options={[
          {
            value: 'workspace',
            label: t('projectPage.visibility.workspace'),
            hint: !access
              ? t('projectPage.visibility.workspaceHintUnknown')
              : limited.length
                ? limited.length > 3
                  ? t('projectPage.visibility.workspaceHintCount', { count: limited.length })
                  : t('projectPage.visibility.workspaceHint', {
                      count: limited.length,
                      names: joinNames(limited, i18n.language),
                    })
                : undefined,
          },
          {
            value: 'private',
            label: t('projectPage.visibility.private'),
            hint: t('projectPage.visibility.privateHint'),
          },
        ]}
      />
      {asking ? (
        <VisibilityQuestion
          project={project}
          to={asking}
          onClose={() => setAsking(null)}
          onConfirm={() => {
            const visibility = asking
            setAsking(null)
            void save(() =>
              // Widening is sent only after its audience was shown and confirmed.
              saveProject({
                visibility,
                confirm_widening: visibility === 'workspace' ? true : undefined,
              }),
            )
          }}
        />
      ) : null}
    </Line>
  )
}

function VisibilityQuestion({
  project,
  to,
  onClose,
  onConfirm,
}: {
  project: Project
  to: Visibility
  onClose: () => void
  onConfirm: () => void
}) {
  const { t } = useTranslation('settings')
  const manages = isAdminRole(useCurrentWorkspace().role)
  const access = useAccess(project.workspace_id, manages)
  const members = useProjectMembers(project.id)
  // Opening it: who gains it, as the server counts it.
  const preview = useQuery({
    queryKey: ['project-widening', project.id],
    queryFn: () =>
      unwrap(
        api.PATCH('/api/v1/projects/{project_id}', {
          params: { path: { project_id: project.id } },
          body: { visibility: 'workspace', dry_run: true },
        }),
      ),
    enabled: to === 'workspace',
    gcTime: 0,
    staleTime: 0,
  })
  const audience =
    access.data && members.data
      ? visibilityChange(
          access.data,
          project.id,
          to,
          members.data.map((member) => member.user_id),
        )
      : null
  const affected = audience ? [...audience.gain, ...audience.lose].map((member) => member.name) : []
  const gained = preview.data?.visibility_change
  const loading =
    to === 'workspace' ? preview.isPending : manages && (access.isPending || members.isPending)
  const failed = to === 'workspace' ? preview.error : null
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={t(
        to === 'workspace'
          ? 'projectPage.visibility.openTitle'
          : 'projectPage.visibility.closeTitle',
        {
          name: project.name,
        },
      )}
      confirmLabel={t(
        to === 'workspace' ? 'projectPage.visibility.openDo' : 'projectPage.visibility.closeDo',
      )}
      destructive={to === 'private'}
      pending={loading}
      onConfirm={() => {
        if (!failed) onConfirm()
      }}
    >
      {loading ? (
        <Skeleton className="h-5 w-64" />
      ) : failed ? (
        <FormAlert>{errorMessage(failed)}</FormAlert>
      ) : to === 'workspace' ? (
        <>
          <p>{t('projectPage.visibility.gain', { count: gained?.gained_total ?? 0 })}</p>
          {affected.length ? (
            <Names names={affected} />
          ) : (
            <GainedRows workspaceId={project.workspace_id} gained={gained?.gained_access ?? []} />
          )}
        </>
      ) : (
        <>
          <p>
            {audience
              ? t('projectPage.visibility.lose', { count: audience.lose.length })
              : t('projectPage.visibility.loseUnknown')}
          </p>
          {affected.length ? <Names names={affected} /> : null}
        </>
      )}
    </ConfirmDialog>
  )
}

function Names({ names }: { names: string[] }) {
  const { t, i18n } = useTranslation('settings')
  return (
    <p className="text-fg">
      {names.length > 8
        ? t('projectPage.visibility.andMore', {
            names: names.slice(0, 8).join(', '),
            count: names.length - 8,
          })
        : joinNames(names, i18n.language)}
    </p>
  )
}
