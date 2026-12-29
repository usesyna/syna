import { Bot, PlugZap, RotateCcw, Settings2, TriangleAlert, UserCheck, Wrench } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconSm, iconXs } from '@/components/ui/icon'
import { canEditIn } from '@/features/pages/roles'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Rule, RuleState } from './api'
import { useRuleCommand } from './api'
import type { Segment } from './sentence'

/** Where a person may create rules: the whole workspace for admins, the projects they edit. */
export function ruleScopes(workspace: Workspace, projects: Project[]): (string | null)[] {
  return [
    ...(isAdminRole(workspace.role) ? [null] : []),
    ...projects.filter(canEditIn).map((project) => project.id),
  ]
}

const DOT: Record<RuleState, string> = {
  active: 'bg-success',
  disabled: 'border-[1.5px] border-fg-subtle',
  paused: 'bg-danger',
  waiting_for_model: 'bg-warning',
}

/** The state of a rule in a word or two, with a dot. */
export function StateLabel({ state, className }: { state: RuleState; className?: string }) {
  const { t } = useTranslation('automations')
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap',
        state === 'paused'
          ? 'text-danger-text'
          : state === 'waiting_for_model'
            ? 'text-warning-text'
            : 'text-fg-muted',
        className,
      )}
    >
      <i aria-hidden className={cn('size-2 shrink-0 rounded-full', DOT[state])} />
      {t(`state.${state}`)}
    </span>
  )
}

/** "Default" and, once changed, "edited": quiet markers next to the name. */
export function RuleMarkers({ rule }: { rule: Pick<Rule, 'is_default' | 'edited'> }) {
  const { t } = useTranslation('automations')
  if (!rule.is_default) return null
  return (
    <Badge tone="neutral" className="font-medium">
      {rule.edited ? t('markers.defaultEdited') : t('markers.default')}
    </Badge>
  )
}

/** The sentence of a rule, with its three parts set apart from the joining words. */
export function SentenceView({ segments, className }: { segments: Segment[]; className?: string }) {
  return (
    <span className={className}>
      {segments.map((segment, index) =>
        segment.part === 'text' ? (
          <span key={index}>{segment.text}</span>
        ) : (
          <span key={index} className="text-fg">
            {segment.text}
          </span>
        ),
      )}
    </span>
  )
}

/** Why a rule does not run, said plainly, and the one thing that fixes it. */
export function StateNote({
  rule,
  compact = false,
  className,
}: {
  rule: Rule
  compact?: boolean
  className?: string
}) {
  const { t } = useTranslation('automations')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const admin = isAdminRole(workspace.role)
  const takeOver = useRuleCommand('take-ownership')
  const resume = useRuleCommand('resume')
  const failed = (error: unknown) =>
    notify({ tone: 'error', title: t('state.fixFailed'), description: errorMessage(error) })

  let icon: ReactNode = <TriangleAlert aria-hidden className={cn(iconSm, 'mt-0.5')} />
  let reason: string
  let fix: ReactNode = null
  if (rule.state === 'waiting_for_model') {
    icon = <PlugZap aria-hidden className={cn(iconSm, 'mt-0.5')} />
    reason = t('reasons.waiting_for_model')
    fix = admin ? (
      <Button asChild size="xs" variant="secondary">
        <Link to={paths.settings(workspace.slug, 'models', 'ws.modelJobs')}>
          <Settings2 aria-hidden className={iconXs} />
          {t('fix.setUpModel')}
        </Link>
      </Button>
    ) : (
      <span className="text-xs text-fg-subtle">{t('fix.askAdminModel')}</span>
    )
  } else if (rule.state === 'paused') {
    const code = rule.pause_code ?? 'unknown'
    reason = t(`reasons.${code}` as 'reasons.unknown', { defaultValue: t('reasons.unknown') })
    if (code === 'owner_lost_access') {
      fix = admin ? (
        <Button
          size="xs"
          variant="secondary"
          loading={takeOver.isPending}
          onClick={() =>
            takeOver.mutate(rule.id, {
              onSuccess: () => notify({ title: t('fix.tookOwnership') }),
              onError: failed,
            })
          }
        >
          <UserCheck aria-hidden className={iconXs} />
          {t('fix.takeOwnership')}
        </Button>
      ) : (
        <span className="text-xs text-fg-subtle">{t('fix.askAdminOwner')}</span>
      )
    } else if (
      (code === 'repeated_failures' ||
        code === 'agent_token_revoked' ||
        code === 'database_moved' ||
        code === 'project_merged' ||
        code === 'project_workspace_moved' ||
        code === 'invite_withdrawn') &&
      rule.can_edit
    ) {
      fix = (
        <Button
          size="xs"
          variant="secondary"
          loading={resume.isPending}
          onClick={() =>
            resume.mutate(rule.id, {
              onSuccess: () => notify({ title: t('fix.resumed') }),
              onError: failed,
            })
          }
        >
          <RotateCcw aria-hidden className={iconXs} />
          {t('fix.resume')}
        </Button>
      )
    } else if (code === 'block_removed') {
      fix = <span className="text-xs text-fg-subtle">{t('fix.blockRemoved')}</span>
    }
  } else {
    return null
  }
  const detail =
    rule.state === 'paused' &&
    rule.pause_code !== 'agent_token_revoked' &&
    rule.pause_code !== 'database_moved' &&
    rule.pause_code !== 'project_merged' &&
    rule.pause_code !== 'project_workspace_moved' &&
    rule.pause_code !== 'invite_withdrawn'
      ? rule.pause_reason
      : null
  return (
    <div
      role="note"
      className={cn(
        'flex flex-wrap items-start gap-x-3 gap-y-2 rounded-md px-3 py-2 text-sm leading-snug',
        rule.state === 'paused' ? 'bg-danger-soft' : 'bg-warning-soft',
        className,
      )}
    >
      <p
        className={cn(
          'flex min-w-0 flex-1 basis-60 items-start gap-2 font-medium',
          rule.state === 'paused' ? 'text-danger-text' : 'text-warning-text',
        )}
      >
        {icon}
        <span>
          {reason}
          {detail && !compact ? (
            <span className="mt-0.5 block font-normal text-fg-muted">
              <Wrench aria-hidden className="mr-1 inline size-3 align-[-1px]" />
              {detail}
            </span>
          ) : null}
        </span>
      </p>
      {fix ? <div className="flex shrink-0 items-center">{fix}</div> : null}
    </div>
  )
}

/** A rule an agent created or changed works within the limits of the agent's token: says so,
 * and lets the owner remove them after confirming. */
export function AgentLimitsNote({ rule, isOwner }: { rule: Rule; isOwner: boolean }) {
  const { t } = useTranslation('automations')
  const notify = useToast()
  const [confirming, setConfirming] = useState(false)
  const remove = useRuleCommand('remove-agent-limits')
  const limits = rule.agent_limits
  if (!limits) return null
  return (
    <div
      role="note"
      className="flex flex-wrap items-start gap-x-3 gap-y-2 rounded-md bg-subtle px-3 py-2 text-sm leading-snug"
    >
      <p className="flex min-w-0 flex-1 basis-60 items-start gap-2 text-fg-muted">
        <Bot aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
        <span>
          {limits.token_name
            ? t('agentLimits.note', { name: limits.token_name })
            : t('agentLimits.noteUnnamed')}
          {rule.pause_code === 'agent_token_revoked' ? (
            <span className="mt-0.5 block">{t('agentLimits.revoked')}</span>
          ) : null}
        </span>
      </p>
      {isOwner ? (
        <div className="flex shrink-0 items-center">
          <Button size="xs" variant="secondary" onClick={() => setConfirming(true)}>
            {t('agentLimits.remove')}
          </Button>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={(open) => {
          setConfirming(open)
          if (!open) remove.reset()
        }}
        title={t('agentLimits.confirmTitle')}
        confirmLabel={t('agentLimits.confirm')}
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          remove.mutate(rule.id, {
            onSuccess: () => {
              setConfirming(false)
              notify({ title: t('agentLimits.removed') })
            },
          })
        }
      >
        <p>{t('agentLimits.confirmBody')}</p>
      </ConfirmDialog>
    </div>
  )
}
