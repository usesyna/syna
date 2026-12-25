import { useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { projectQuery, useProjectNames, useProjects, useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Checkbox } from '@/components/ui/Checkbox'
import { useUpdateSettings } from '@/features/notifications/api'
import type { Settings, SettingsChange } from '@/features/notifications/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { WhichWorkspace } from './WhichWorkspace'

/** The summary of the day on Home: whether it shows, and the projects it follows. */
export function BriefingLine({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('settings')
  // A guest reads no projects: those workspaces have nothing to follow.
  const workspaces = useWorkspaces().filter((item) => item.role !== 'guest')
  const nameThem = useProjectNames()
  const projects = useQueries({
    queries: workspaces.map((item) => projectQuery(item.id)),
    combine: (lists) => ({
      data: lists.flatMap((list) => list.data ?? []),
      isPending: lists.some((list) => list.isPending),
    }),
  })
  const { save, saving } = useSaveLine('you.briefing')
  const { mutateAsync } = useUpdateSettings()
  const { briefing_enabled: on, briefing_hidden_projects: hidden } = settings
  const change = (next: SettingsChange, back: SettingsChange) =>
    void save(() => mutateAsync(next), { undo: () => mutateAsync(back), keepOpen: true })

  const followed = nameThem(projects.data.filter((project) => !hidden.includes(project.id)))
  let value: string | undefined
  if (!on) value = t('youNotifications.briefing.no')
  else if (projects.isPending) value = undefined
  else if (followed.length === projects.data.length && followed.length)
    value = t('youNotifications.briefing.all')
  else if (!followed.length) value = t('youNotifications.briefing.messages')
  else if (followed.length <= 3)
    value = t('youNotifications.briefing.some', {
      projects: joinNames(
        followed.map((project) => project.name),
        i18n.language,
      ),
    })
  else value = t('youNotifications.briefing.many', { count: followed.length })

  return (
    <Line id="you.briefing" value={value}>
      <div className="grid gap-4">
        <Choices
          label={t('youNotifications.briefing.label')}
          value={on ? 'yes' : 'no'}
          disabled={saving}
          onChoose={(next) =>
            change({ briefing_enabled: next === 'yes' }, { briefing_enabled: on })
          }
          options={[
            {
              value: 'yes',
              label: t('youNotifications.briefing.yes'),
              hint: t('youNotifications.briefing.yesHint'),
            },
            { value: 'no', label: t('youNotifications.briefing.no') },
          ]}
        />
        {on && workspaces.length ? (
          <Followed
            hidden={hidden}
            onChange={(next) =>
              change({ briefing_hidden_projects: next }, { briefing_hidden_projects: hidden })
            }
          />
        ) : null}
      </div>
    </Line>
  )
}

/** The projects of one workspace at a time, starting from the one on screen. */
function Followed({
  hidden,
  onChange,
}: {
  hidden: string[]
  onChange: (hidden: string[]) => void
}) {
  const { t } = useTranslation('settings')
  const { t: tOld } = useTranslation('notifications')
  const current = useCurrentWorkspace()
  const workspaces = useWorkspaces().filter((item) => item.role !== 'guest')
  const [picked, setPicked] = useState(current.id)
  const workspace = workspaces.find((item) => item.id === picked) ?? workspaces[0]!
  const projects = useProjects(workspace.id)
  return (
    <fieldset className="grid justify-items-start gap-2">
      <legend className="mb-2 text-sm font-semibold">
        {t('youNotifications.briefing.projects')}
      </legend>
      <WhichWorkspace workspaces={workspaces} value={workspace.id} onChange={setPicked} />
      {projects.isError ? (
        <LoadError
          error={projects.error}
          onRetry={() => void projects.refetch()}
          className="p-0 sm:p-0"
        />
      ) : projects.isPending ? (
        <ListLoading rows={2} />
      ) : projects.data.length ? (
        <div className="grid justify-items-start">
          {projects.data.map((project) => (
            <Checkbox
              key={project.id}
              className="min-h-8 max-[760px]:min-h-11"
              label={project.name}
              checked={!hidden.includes(project.id)}
              onCheckedChange={(checked) =>
                onChange(
                  checked ? hidden.filter((id) => id !== project.id) : [...hidden, project.id],
                )
              }
            />
          ))}
        </div>
      ) : (
        <Help>{tOld('settings.briefing.noProjects')}</Help>
      )}
      <Help>{t('youNotifications.briefing.projectsHelp')}</Help>
    </fieldset>
  )
}
