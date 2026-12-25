import { useTranslation } from 'react-i18next'
import { isAdminRole, useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { IconPicker } from '@/features/pages/IconPicker'
import { useProjectScope } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { audienceOfProject } from '../access'
import { useAccess } from '../api'
import { useSaveLine } from '../lines/context'
import { Choices, Help, SaveField } from '../lines/controls'
import { Advanced, AdvancedGroup, Line, Section } from '../lines/Line'
import { useLineName } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import {
  ArchiveLine,
  DefaultLine,
  DeleteLine,
  DisplayLines,
  ExportLine,
  FactsLine,
  GuideLine,
  MoveLine,
  TemplateLine,
  VerifyLines,
} from './project/MoreLines'
import { PeopleLine } from './project/PeopleLine'
import { useSaveProject } from './project/save'
import { VisibilityLine } from './project/VisibilityLine'

/** The settings of one project: every member reads the main ones, who manages it changes them. */
export default function ProjectPage() {
  const project = useProjectScope()
  if (!project) return null
  return <ProjectLines key={project.id} project={project} />
}

function ProjectLines({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const manager = isAdminRole(workspace.role)
  const personal = workspace.kind === 'personal'
  return (
    <SettingsPage
      page="project.project"
      title={
        <span className="flex items-center gap-3">
          <Avatar name={project.name} icon={project.icon} shape="square" size="xl" decorative />
          <span className="min-w-0 wrap-anywhere">{project.name}</span>
        </span>
      }
    >
      <Section title={t('projectPage.sections.project')}>
        <NameLine project={project} />
        <IconLine project={project} />
      </Section>
      <Section title={personal ? undefined : t('projectPage.sections.access')}>
        {personal ? null : (
          <>
            <VisibilityLine project={project} />
            <PeopleLine project={project} />
          </>
        )}
        <StartLevelLine project={project} />
      </Section>
      {/* What follows reads things the server gives only to who manages the project. */}
      {isAdminRole(project.role) || manager ? (
        <Advanced summary={t('projectPage.advanced')}>
          <AdvancedGroup title={t('projectPage.groups.syna')}>
            <FactsLine project={project} />
            <GuideLine project={project} />
            {manager ? <DefaultLine project={project} /> : null}
          </AdvancedGroup>
          <AdvancedGroup title={t('projectPage.groups.verify')}>
            <VerifyLines project={project} />
          </AdvancedGroup>
          <AdvancedGroup title={t('projectPage.groups.display')}>
            <DisplayLines project={project} />
          </AdvancedGroup>
          <AdvancedGroup title={t('projectPage.groups.close')}>
            {manager ? <TemplateLine project={project} /> : null}
            <ExportLine project={project} />
            <MoveLine project={project} />
            <ArchiveLine project={project} />
            <DeleteLine project={project} />
          </AdvancedGroup>
        </Advanced>
      ) : null}
    </SettingsPage>
  )
}

function NameLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('project.name')
  const { save, saving } = useSaveLine('project.name')
  const saveProject = useSaveProject(project)
  return (
    <Line id="project.name" value={project.name}>
      <SaveField
        label={label}
        value={project.name}
        maxLength={120}
        autoComplete="off"
        saving={saving}
        validate={(value) => (value ? null : t('projectPage.nameRequired'))}
        onSave={(name) =>
          void save(() => saveProject({ name }), {
            undo: () => saveProject({ name: project.name }),
          })
        }
      />
    </Line>
  )
}

function IconLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const { save, saving } = useSaveLine('project.icon')
  const saveProject = useSaveProject(project)
  const current = project.icon ?? null
  return (
    <Line id="project.icon" value={current ?? t('projectPage.icon.none')}>
      <div className="grid justify-items-start gap-2.5">
        <IconPicker
          value={current}
          onChange={(icon) =>
            void save(() => saveProject({ icon }), {
              undo: () => saveProject({ icon: current }),
            })
          }
        >
          <Button type="button" loading={saving}>
            {t(current ? 'projectPage.icon.change' : 'projectPage.icon.add')}
          </Button>
        </IconPicker>
        <Help>{t('projectPage.icon.help')}</Help>
      </div>
    </Line>
  )
}

function StartLevelLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const label = useLineName()('project.startLevel')
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id)
  const company = workspace.kind !== 'personal'
  // Only who manages the workspace can know who reads what.
  const access = useAccess(workspace.id, company && isAdminRole(workspace.role)).data
  const { save, saving } = useSaveLine('project.startLevel')
  const saveProject = useSaveProject(project)
  const people = access ? audienceOfProject(access, project.id)?.readers : undefined
  const readers = (rank: number) =>
    people?.filter(({ member }) => member.clearance_rank >= rank).length
  const current = levels.data?.find((level) => level.rank === project.default_level_rank)
  const count = readers(project.default_level_rank)
  return (
    <Line
      id="project.startLevel"
      value={current ? levelName(current, tCommon) : levels.isPending ? undefined : ''}
      why={count === undefined ? undefined : t('projectPage.startLevel.read', { count })}
    >
      <div className="grid gap-2.5">
        <Choices
          label={label}
          value={String(project.default_level_rank)}
          disabled={saving}
          onChoose={(next) =>
            void save(() => saveProject({ default_level_rank: Number(next) }), {
              undo: () => saveProject({ default_level_rank: project.default_level_rank }),
            })
          }
          // Nobody assigns a level above their own clearance.
          options={(levels.data ?? [])
            .filter((level) => level.rank <= workspace.clearance_rank)
            .map((level) => {
              const read = readers(level.rank)
              return {
                value: String(level.rank),
                label: levelName(level, tCommon),
                hint:
                  read === undefined
                    ? undefined
                    : t('projectPage.startLevel.read', { count: read }),
              }
            })}
        />
        <Help>{t('projectPage.startLevel.help')}</Help>
      </div>
    </Line>
  )
}
