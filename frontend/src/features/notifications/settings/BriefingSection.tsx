import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useProjects, useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Switch } from '@/components/ui/Checkbox'
import { Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import type { Settings } from '../api'
import { useSave } from './useChange'

/** The morning briefing of Home: whether it shows, and the projects it covers. */
export function BriefingSection({ settings }: { settings: Settings }) {
  const { t } = useTranslation('notifications')
  const { save } = useSave()
  const enabled = settings.briefing_enabled
  return (
    <div className="grid max-w-[34rem] gap-5">
      <div className="grid gap-1.5">
        <Switch
          label={t('settings.briefing.switch')}
          checked={enabled}
          onCheckedChange={(checked) => save({ briefing_enabled: checked })}
        />
        <p className="text-sm text-fg-subtle">{t('settings.briefing.help')}</p>
      </div>
      <fieldset className="grid gap-3" disabled={!enabled}>
        <legend className="text-sm font-semibold">{t('settings.briefing.projects')}</legend>
        <p className="text-sm text-fg-subtle">{t('settings.briefing.projectsHelp')}</p>
        <Projects
          hidden={settings.briefing_hidden_projects}
          disabled={!enabled}
          onChange={(hidden) => save({ briefing_hidden_projects: hidden })}
        />
      </fieldset>
    </div>
  )
}

/** The projects of one workspace at a time, starting from the one in use; on means covered. */
function Projects({
  hidden,
  disabled,
  onChange,
}: {
  hidden: string[]
  disabled: boolean
  onChange: (hidden: string[]) => void
}) {
  const { t } = useTranslation('notifications')
  const current = useCurrentWorkspace()
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const [chosen, setChosen] = useState(current.id)
  const workspace = workspaces.find((item) => item.id === chosen) ?? current
  const projects = useProjects(workspace.id)
  let list
  if (projects.isError) {
    list = <LoadError error={projects.error} onRetry={() => void projects.refetch()} />
  } else if (projects.isPending && projects.fetchStatus !== 'idle') {
    list = <ListLoading rows={2} />
  } else if (!projects.data?.length) {
    list = <p className="text-sm text-fg-muted">{t('settings.briefing.noProjects')}</p>
  } else {
    list = (
      <div className="grid gap-2.5">
        {projects.data.map((project) => (
          <Switch
            key={project.id}
            label={project.name}
            checked={!hidden.includes(project.id)}
            disabled={disabled}
            onCheckedChange={(checked) =>
              onChange(checked ? hidden.filter((id) => id !== project.id) : [...hidden, project.id])
            }
          />
        ))}
      </div>
    )
  }
  return (
    <>
      {workspaces.length > 1 ? (
        <Select
          aria-label={t('settings.briefing.workspace')}
          className="w-64 max-w-full"
          value={workspace.id}
          onChange={(event) => setChosen(event.target.value)}
        >
          {workspaces.map((item) => (
            <option key={item.id} value={item.id}>
              {item.icon ? `${item.icon} ` : ''}
              {label(item)}
            </option>
          ))}
        </Select>
      ) : null}
      {list}
    </>
  )
}
