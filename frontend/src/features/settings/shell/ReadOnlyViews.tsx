import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import type { Level, Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useWorkspaceRules } from '../api'
import type { WorkspaceRules } from '../api'

/** The clearance of an owner: everything. */
const UNLIMITED_CLEARANCE = 2147483647

/*
 * What a member who manages nothing reads of a workspace's settings: the rules that apply to
 * them, from `GET /rules`, never the admins' own controls. Each value carries a lock.
 */

function Row({
  label,
  help,
  children,
  lock = true,
}: {
  label: ReactNode
  help?: ReactNode
  children: ReactNode
  lock?: boolean
}) {
  return (
    <div className="grid gap-x-6 gap-y-1 border-b border-border py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
      <div className="min-w-0">
        <div className="font-medium text-fg">{label}</div>
        {help ? <div className="text-sm text-fg-subtle">{help}</div> : null}
      </div>
      <div className="inline-flex min-w-0 items-center gap-1.5 text-sm font-medium text-fg-muted sm:justify-end">
        {children}
        {lock ? <Lock aria-hidden className="size-3.5 shrink-0 text-fg-subtle" /> : null}
      </div>
    </div>
  )
}

function Rows({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="mt-2 max-w-160">
      {title ? (
        <h2 className="mb-1 font-display text-lg font-semibold tracking-heading">{title}</h2>
      ) : null}
      <div className="border-t border-border">{children}</div>
    </section>
  )
}

function useRules(workspace: Workspace) {
  return useWorkspaceRules(workspace.id, workspace.role !== 'guest')
}

function Loading({
  query,
  children,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown }
  children: () => ReactNode
}) {
  if (query.isPending) return <ListLoading rows={3} />
  if (query.isError) {
    return (
      <LoadError error={query.error} onRetry={() => void query.refetch()} className="p-0 sm:p-0" />
    )
  }
  return <>{children()}</>
}

export function GeneralView({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const name = useWorkspaceLabel()(workspace)
  const rules = useRules(workspace)
  return (
    <>
      <Rows>
        <Row label={t('shell.view.name')}>
          <span className="inline-flex items-center gap-1.5">
            <Avatar name={name} icon={workspace.icon} size="xs" shape="square" decorative />
            {name}
          </span>
        </Row>
      </Rows>
      {workspace.role === 'guest' ? null : (
        <div className="mt-8">
          <Loading query={rules}>{() => <GeneralRules rules={rules.data!} name={name} />}</Loading>
        </div>
      )}
    </>
  )
}

function GeneralRules({ rules, name }: { rules: WorkspaceRules; name: string }) {
  const { t } = useTranslation('settings')
  return (
    <Rows title={t('shell.view.rules')}>
      <Row label={t('shell.view.twoStep')} help={t('shell.view.twoStepHelp', { name })}>
        {rules.require_two_step ? t('shell.view.twoStepOn') : t('shell.view.twoStepOff')}
      </Row>
      <Row label={t('shell.view.outside')} help={t('shell.view.outsideHelp', { name })}>
        {rules.notification_text_limit === 'summary'
          ? t('shell.view.outsideSummary')
          : t('shell.view.outsideFull')}
      </Row>
      <Row label={t('shell.view.direct')}>
        {rules.index_direct_messages ? t('shell.view.directOn') : t('shell.view.directOff')}
      </Row>
    </Rows>
  )
}

export function LevelsView({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const levels = useLevels(workspace.id)
  return (
    <Loading query={levels}>
      {() => (
        <Rows>
          {levels.data!.map((level) => (
            <Row key={level.rank} label={<LevelTag level={level} />}>
              {null}
            </Row>
          ))}
          <Row label={t('shell.view.yourLevel')}>
            <YourLevel workspace={workspace} levels={levels.data!} />
          </Row>
        </Rows>
      )}
    </Loading>
  )
}

function YourLevel({ workspace, levels }: { workspace: Workspace; levels: Level[] }) {
  const { t } = useTranslation('settings')
  if (workspace.clearance_rank >= UNLIMITED_CLEARANCE) return <>{t('shell.view.yourLevelAll')}</>
  const top = [...levels].reverse().find((level) => level.rank <= workspace.clearance_rank)
  return top ? <LevelTag level={top} plain /> : null
}

export function ModelsView({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const name = useWorkspaceLabel()(workspace)
  const rules = useRules(workspace)
  const levels = useLevels(workspace.id)
  return (
    <Loading query={rules}>
      {() => {
        const ceiling = rules.data!.external_processing_max_rank
        const level = levels.data?.find((item) => item.rank === ceiling)
        return (
          <Rows>
            {rules.data!.models.map((slot) => (
              <Row
                key={slot.slot}
                label={t(`shell.view.${slot.slot}`)}
                help={t(`shell.view.${slot.slot}Help`)}
              >
                {!slot.configured || !slot.model
                  ? t('shell.view.notConfigured')
                  : slot.source === 'workspace'
                    ? t('shell.view.fromWorkspace', { model: slot.model, name })
                    : t('shell.view.fromServer', { model: slot.model })}
              </Row>
            ))}
            <Row label={t('shell.view.ceiling')} help={t('shell.view.ceilingHelp')}>
              {ceiling === null ? (
                t('shell.view.ceilingNone')
              ) : level ? (
                <LevelTag level={level} plain />
              ) : null}
            </Row>
          </Rows>
        )
      }}
    </Loading>
  )
}

export function CallsView({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const rules = useRules(workspace)
  return (
    <Loading query={rules}>
      {() => (
        <Rows>
          <Row label={t('shell.view.calls')} help={t('shell.view.callsHelp')}>
            {t(`shell.view.callModes.${rules.data!.calls}`)}
          </Row>
        </Rows>
      )}
    </Loading>
  )
}

/** A project's settings as everyone who opens it knows them: the header of its page says as much. */
export function ProjectView({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('settings')
  const name = useWorkspaceLabel()(workspace)
  const levels = useLevels(workspace.id)
  const level = levels.data?.find((item) => item.rank === project.default_level_rank)
  return (
    <Rows>
      <Row lock={false} label={t('shell.view.name')}>
        <span className="inline-flex items-center gap-1.5">
          {project.icon ? <span aria-hidden>{project.icon}</span> : null}
          {project.name}
        </span>
      </Row>
      {workspace.kind === 'personal' ? null : (
        <Row lock={false} label={t('shell.view.visibility')}>
          {project.visibility === 'private'
            ? t('shell.view.visibilityPrivate', { name })
            : t('shell.view.visibilityWorkspace', { name })}
        </Row>
      )}
      <Row lock={false} label={t('shell.view.level')} help={t('shell.view.levelHelp')}>
        {level ? <LevelTag level={level} plain /> : null}
      </Row>
      <Row lock={false} label={t('shell.view.review')}>
        {project.fact_review_mode === 'queue'
          ? t('shell.view.reviewQueue')
          : t('shell.view.reviewAuto')}
      </Row>
    </Rows>
  )
}
