import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useInstance, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/Button'
import { ExportPanel } from '@/features/exports/ExportPanel'
import { displayChoice, displayFromChoice, displayOptions } from '@/features/pages/page/display'
import type { DisplayValue, PageDisplayField } from '@/features/pages/page/display'
import { ProjectTemplatesSection, useProjectTemplates } from '@/features/projects/ProjectTemplates'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { AgentGuideSection, useAgentGuide } from '../../AgentGuideSection'
import { useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { ActionLine, Line, OutsideSearch, SwitchLine } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { PageOverrideList } from '../../PageDisplaySettings'
import { ProjectMergeAction } from '../../ProjectMergeDialog'
import { useArchiveProject } from '../../trash/api'
import { ProjectTrashDialog } from '../../trash/DeleteTenancy'
import { useSaveProject } from './save'

type ReviewMode = Schemas['FactReviewMode']
type Days = NonNullable<Schemas['ProjectUpdate']['verification_days']>
const DAYS: Days[] = [30, 90, 180, 0]

export function FactsLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('project.facts')
  const { save, saving } = useSaveLine('project.facts')
  const saveProject = useSaveProject(project)
  const current = project.fact_review_mode
  return (
    <Line id="project.facts" value={t(`projectPage.facts.${current}`)}>
      <Choices<ReviewMode>
        label={label}
        value={current}
        disabled={saving}
        onChoose={(next) =>
          void save(() => saveProject({ fact_review_mode: next }), {
            undo: () => saveProject({ fact_review_mode: current }),
          })
        }
        options={(['auto', 'queue'] as const).map((value) => ({
          value,
          label: t(`projectPage.facts.${value}`),
          hint: t(`projectPage.facts.${value}Hint`),
        }))}
      />
    </Line>
  )
}

export function GuideLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const scope = { kind: 'project', projectId: project.id } as const
  const guide = useAgentGuide(scope)
  const lines = guide.data?.markdown.split('\n').filter((line) => line.trim()).length
  return (
    <Line
      id="project.guide"
      full
      value={
        guide.isError
          ? ''
          : lines === undefined
            ? undefined
            : lines
              ? t('projectPage.guide.lines', { count: lines })
              : t('projectPage.guide.none')
      }
    >
      <AgentGuideSection scope={scope} editable standalone />
    </Line>
  )
}

export function DefaultLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const { save } = useSaveLine('project.default')
  const holder = useProjects(project.workspace_id).data?.find((item) => item.is_default)
  return (
    <SwitchLine
      id="project.default"
      checked={project.is_default}
      // The job is only handed over, from the project that takes it.
      disabled={project.is_default || project.archived}
      value={
        project.is_default
          ? t('projectPage.default.yes')
          : holder
            ? t('projectPage.default.no', { project: holder.name })
            : t('projectPage.default.nobody')
      }
      why={project.is_default ? t('projectPage.default.how') : undefined}
      onCheckedChange={() =>
        void save(async () => {
          await unwrap(
            api.POST('/api/v1/projects/{project_id}/make-default', {
              params: { path: { project_id: project.id } },
            }),
          )
          await queryClient.invalidateQueries()
        })
      }
    />
  )
}

export function VerifyLines({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('project.verifyEvery')
  const every = useSaveLine('project.verifyEvery')
  const reset = useSaveLine('project.verifyReset')
  const saveProject = useSaveProject(project)
  const days = project.verification_days ?? 90
  const resets = project.verification_reset_on_edit ?? false
  const nameOf = (value: number) =>
    value ? t('projectPage.verify.days', { count: value }) : t('projectPage.verify.never')
  return (
    <>
      <Line id="project.verifyEvery" value={nameOf(days)}>
        <div className="grid gap-2.5">
          <Choices
            label={label}
            value={String(days)}
            disabled={every.saving}
            onChoose={(next) =>
              void every.save(() => saveProject({ verification_days: Number(next) as Days }), {
                undo: () => saveProject({ verification_days: days }),
              })
            }
            options={DAYS.map((value) => ({ value: String(value), label: nameOf(value) }))}
          />
          <Help>{t('projectPage.verify.help')}</Help>
        </div>
      </Line>
      <SwitchLine
        id="project.verifyReset"
        checked={resets}
        value={t(resets ? 'projectPage.verify.again' : 'projectPage.verify.stays')}
        onCheckedChange={(checked) =>
          void reset.save(() => saveProject({ verification_reset_on_edit: checked }), {
            undo: () => saveProject({ verification_reset_on_edit: !checked }),
          })
        }
      />
    </>
  )
}

const DISPLAY = [
  ['project.width', 'full_width'],
  ['project.subpages', 'show_subpages'],
  ['project.backlinks', 'show_backlinks'],
  ['project.rowFields', 'page_layout'],
] as const

export function DisplayLines({ project }: { project: Project }) {
  const workspace = useCurrentWorkspace()
  return (
    <>
      {DISPLAY.map(([id, field]) => (
        <DisplayLine key={id} id={id} field={field} project={project} />
      ))}
      <OutsideSearch>
        <PageOverrideList workspace={workspace} project={project} />
      </OutsideSearch>
    </>
  )
}

function DisplayLine({
  id,
  field,
  project,
}: {
  id: (typeof DISPLAY)[number][0]
  field: PageDisplayField
  project: Project
}) {
  const { t } = useTranslation('settings')
  const label = useLineName()(id)
  const workspace = useCurrentWorkspace()
  const layout = useInstance().data?.page_layout ?? 'stacked'
  const { save, saving } = useSaveLine(id)
  const saveProject = useSaveProject(project)
  const own = project.page_display?.[field] ?? null
  const inherited: DisplayValue =
    workspace.page_display?.[field] ?? (field === 'page_layout' ? layout : true)
  const nameOf = (value: DisplayValue) =>
    t(`projectPage.display.${field}.${String(value)}` as 'projectPage.display.full_width.true')
  const now = t('projectPage.display.now', { choice: nameOf(inherited) })
  const change = (value: DisplayValue | null) => saveProject({ page_display: { [field]: value } })
  return (
    <Line
      id={id}
      value={own === null ? t('projectPage.display.inherit') : nameOf(own)}
      why={own === null ? now : undefined}
    >
      <Choices
        label={label}
        value={displayChoice(own)}
        disabled={saving}
        onChoose={(next) =>
          void save(() => change(displayFromChoice(field, next)), { undo: () => change(own) })
        }
        options={[
          { value: 'inherit', label: t('projectPage.display.inherit'), hint: now },
          ...displayOptions(field).map((value) => ({
            value: displayChoice(value),
            label: nameOf(value),
          })),
        ]}
      />
    </Line>
  )
}

export function TemplateLine({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('settings')
  const saved = useProjectTemplates(project.id)
  const names = saved.data?.filter((item) => item.deleted_at === null).map((item) => item.name)
  return (
    <Line
      id="project.template"
      full
      value={
        names?.length
          ? t('projectPage.template.yes', { names: joinNames(names, i18n.language) })
          : t('projectPage.template.none')
      }
    >
      <ProjectTemplatesSection project={project} />
    </Line>
  )
}

export function ExportLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  return (
    <Line id="project.export" value={t('projectPage.export')}>
      <ExportPanel workspaceId={project.workspace_id} project={project} />
    </Line>
  )
}

export function MoveLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  return (
    <ActionLine
      id="project.move"
      value={t('projectPage.move')}
      action={<ProjectMergeAction project={project} />}
    />
  )
}

export function ArchiveLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const archive = useArchiveProject(project.workspace_id, project)
  const [asking, setAsking] = useState(false)
  if (project.is_default)
    return (
      <Line
        id="project.archive"
        fixed
        value={t('projectPage.archive.no')}
        why={t('projectPage.archive.why')}
      />
    )
  return (
    <>
      <ActionLine
        id="project.archive"
        value={t(project.archived ? 'projectPage.archive.archived' : 'projectPage.archive.value')}
        action={
          <Button
            loading={archive.isPending}
            onClick={() => (project.archived ? archive.mutate(false) : setAsking(true))}
          >
            {t(project.archived ? 'projectPage.archive.back' : 'projectPage.archive.do')}
          </Button>
        }
      />
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('projectPage.archive.title', { name: project.name })}
        confirmLabel={t('projectPage.archive.do')}
        pending={archive.isPending}
        onConfirm={() => archive.mutate(true, { onSettled: () => setAsking(false) })}
      >
        <p>{t('projectPage.archive.body')}</p>
      </ConfirmDialog>
    </>
  )
}

export function DeleteLine({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  return (
    <>
      <ActionLine
        id="project.delete"
        value={t('projectPage.delete.value')}
        action={
          <Button
            ref={trigger}
            variant="ghost"
            onClick={() => setOpen(true)}
            className="text-danger-text"
          >
            {t('projectPage.delete.do')}
          </Button>
        }
      />
      {open ? (
        <ProjectTrashDialog
          project={project}
          close={() => setOpen(false)}
          focusTrigger={() => trigger.current?.focus()}
        />
      ) : null}
    </>
  )
}
