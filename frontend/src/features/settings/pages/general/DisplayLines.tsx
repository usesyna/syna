import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useInstance, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { pageKeys } from '@/features/pages/api'
import { pageDisplayFields, rowPageLayouts } from '@/features/pages/page/display'
import type { RowPageLayout } from '@/features/pages/page/display'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { usePageState, useSaveLine } from '../../lines/context'
import { Choices, Help } from '../../lines/controls'
import { Line, SwitchLine } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { pageEditable } from '../../lines/registry'
import { PageOverrideList } from '../../PageDisplaySettings'
import { Item, Items, LineFailed, touch, useAccessTo } from '../pieces'
import { useSaveWorkspace } from './save'

export function WidthLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.width')
  const wide = useCurrentWorkspace().page_display.full_width ?? true
  const { save, saving } = useSaveLine('ws.width')
  const saveWorkspace = useSaveWorkspace()
  const change = (full_width: boolean) => saveWorkspace({ page_display: { full_width } })
  return (
    <Line id="ws.width" value={t(wide ? 'wsGeneral.width.wide' : 'wsGeneral.width.narrow')}>
      <Choices<'narrow' | 'wide'>
        label={label}
        value={wide ? 'wide' : 'narrow'}
        disabled={saving}
        onChoose={(next) => void save(() => change(next === 'wide'), { undo: () => change(wide) })}
        options={(['narrow', 'wide'] as const).map((value) => ({
          value,
          label: t(`wsGeneral.width.${value}`),
          hint: t(`wsGeneral.width.${value}Hint`),
        }))}
      />
    </Line>
  )
}

export function BottomLine({
  id,
  field,
}: {
  id: 'ws.subpages' | 'ws.backlinks'
  field: 'show_subpages' | 'show_backlinks'
}) {
  const { t } = useTranslation('settings')
  const shown = useCurrentWorkspace().page_display[field] ?? true
  const { save } = useSaveLine(id)
  const saveWorkspace = useSaveWorkspace()
  const change = (value: boolean) => saveWorkspace({ page_display: { [field]: value } })
  return (
    <SwitchLine
      id={id}
      value={t(shown ? 'wsGeneral.shown' : 'wsGeneral.hidden')}
      checked={shown}
      onCheckedChange={(next) => void save(() => change(next), { undo: () => change(shown) })}
    />
  )
}

export function RowFieldsLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.rowFields')
  const chosen = useCurrentWorkspace().page_display.page_layout ?? null
  const server = useInstance().data?.page_layout
  const { save, saving } = useSaveLine('ws.rowFields')
  const saveWorkspace = useSaveWorkspace()
  const change = (page_layout: RowPageLayout | null) =>
    saveWorkspace({ page_display: { page_layout } })
  const nameOf = (layout: RowPageLayout | null) => t(`wsGeneral.rowFields.${layout ?? 'server'}`)
  return (
    <Line id="ws.rowFields" value={nameOf(chosen)}>
      <Choices<RowPageLayout | 'server'>
        label={label}
        value={chosen ?? 'server'}
        disabled={saving}
        onChoose={(next) =>
          void save(() => change(next === 'server' ? null : next), { undo: () => change(chosen) })
        }
        options={[
          {
            value: 'server',
            label: nameOf(null),
            hint: server
              ? t('wsGeneral.rowFields.now', { choice: nameOf(server).toLocaleLowerCase() })
              : undefined,
          },
          ...rowPageLayouts.map((value) => ({ value, label: nameOf(value) })),
        ]}
      />
    </Line>
  )
}

/** Names of projects said one by one before "and 3 more". */
const MOST_NAMES = 3

export function DifferentLine() {
  return useAccessTo('ws.different') === 'hidden' ? null : <Different />
}

function Different() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const { page, viewer } = usePageState()
  const manages = pageEditable(page, viewer)
  const projects = useProjects(workspace.id)
  // Only how many: the list below asks for the pages themselves.
  const pages = useQuery({
    queryKey: [...pageKeys.all, 'display-overrides-count', workspace.id],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/page-display-overrides', {
          params: { path: { workspace_id: workspace.id }, query: { limit: 1 } },
        }),
      ),
  })
  if (projects.isError) return <LineFailed id="ws.different" query={projects} />
  const different = projects.data?.filter((project) =>
    pageDisplayFields.some((field) => project.page_display?.[field] != null),
  )
  const names = (different ?? []).map((project) => project.name)
  const count = pages.data?.total ?? 0
  const parts = [
    names.length > MOST_NAMES
      ? t('wsGeneral.different.more', {
          names: names.slice(0, MOST_NAMES).join(', '),
          count: names.length - MOST_NAMES,
        })
      : names.length
        ? joinNames(names, i18n.language)
        : t('wsGeneral.different.none'),
    ...(count ? [t('wsGeneral.different.pages', { count })] : []),
  ]
  return (
    <Line
      id="ws.different"
      readable
      value={different && !pages.isPending ? parts.join(', ') : undefined}
    >
      <div className="grid gap-3">
        {different?.length ? (
          <Items>
            {different.map((project) => (
              <Item
                key={project.id}
                icon={
                  <Avatar
                    name={project.name}
                    icon={project.icon}
                    size="xs"
                    shape="square"
                    decorative
                  />
                }
                title={project.name}
                sub={<Choice project={project} />}
                end={
                  manages ? (
                    <Button asChild size="sm" className={touch}>
                      <Link
                        aria-label={t('wsGeneral.different.openNamed', { name: project.name })}
                        to={settingsPaths.project(workspace.slug, project.slug, 'project.width')}
                      >
                        {t('wsGeneral.different.open')}
                      </Link>
                    </Button>
                  ) : null
                }
              />
            ))}
          </Items>
        ) : (
          <p className="text-fg-muted">{t('wsGeneral.different.allFollow')}</p>
        )}
        <PageOverrideList workspace={workspace} />
        <Help>{t('pageDisplay.existing')}</Help>
      </div>
    </Line>
  )
}

/** "Wide pages, fields in the side panel": only what the project chose for itself. */
function Choice({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const display = project.page_display
  const parts = [
    display?.full_width != null &&
      t(display.full_width ? 'wsGeneral.different.wide' : 'wsGeneral.different.narrow'),
    display?.show_subpages != null &&
      t(display.show_subpages ? 'wsGeneral.different.subpages' : 'wsGeneral.different.noSubpages'),
    display?.show_backlinks != null &&
      t(display.show_backlinks ? 'wsGeneral.different.linked' : 'wsGeneral.different.noLinked'),
    display?.page_layout != null && t(`wsGeneral.different.${display.page_layout}`),
  ].filter(Boolean)
  return <span className="block first-letter:uppercase">{parts.join(', ')}</span>
}
