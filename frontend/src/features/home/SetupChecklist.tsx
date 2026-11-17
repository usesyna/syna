import { Check } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { hasCapability, useInstance, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useTokens } from '@/features/account/tokens'
import { useInvites, useMembers } from '@/features/people/api'
import { useConnections } from '@/features/sources/api'
import { useModels } from '@/features/settings/api'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { buildChecklist, isSettled } from './checklist'
import type { StepId } from './checklist'
import { useChecklistDismissed } from './dismissal'

/**
 * What is left to set up, from what the API reports. For the people who run the workspace; it
 * disappears when everything is done, and stays away once hidden in this browser.
 */
export function SetupChecklist({
  workspace,
  quiet = false,
  onShownChange,
}: {
  workspace: Workspace
  /** Under the ways to begin: no filled button, and no source step (they offer it). */
  quiet?: boolean
  /** Whether the checklist takes the home, loading included. */
  onShownChange?: (shown: boolean) => void
}) {
  const { t } = useTranslation('home')
  const me = useMe().data
  const userId = me?.user.id ?? ''
  const [hidden, hide] = useChecklistDismissed(userId, workspace.id)
  const instance = useInstance()
  const isCompany = workspace.kind === 'company'
  const models = useModels(workspace.id)
  const connections = useConnections(workspace.id)
  const members = useMembers(workspace.id, isCompany)
  const invites = useInvites(workspace.id, isCompany)
  const agentsAvailable = hasCapability(instance.data, 'mcp')
  const tokens = useTokens()

  const chat = models.data?.find((slot) => slot.slot === 'chat')
  const all = buildChecklist({
    kind: workspace.kind,
    // A workspace may bring its own key; the instance default counts when it cannot be read.
    modelConfigured: chat
      ? chat.configured
      : models.isError
        ? instance.data?.services?.chat_model
        : undefined,
    sourceCount: connections.data?.length,
    memberCount: isCompany ? members.data?.length : undefined,
    pendingInvites: isCompany ? invites.data?.length : undefined,
    hasPassword: me?.user.has_password ?? false,
    twoStepEnabled: me?.user.two_step_enabled ?? false,
    twoStepAvailable: hasCapability(instance.data, 'two_step_verification'),
    agentsAvailable,
    agentCalls: agentsAvailable
      ? tokens.data?.reduce((total, token) => total + token.mcp_calls, 0)
      : undefined,
  })

  // Under the ways to begin, connecting a source is already offered by its own card.
  const steps = quiet ? all.filter((step) => step.id !== 'source') : all
  const settled = isSettled(steps)
  const done = steps.filter((step) => step.done).length
  const shown = !hidden && Boolean(me) && (!settled || done < steps.length)
  useEffect(() => onShownChange?.(shown), [shown, onShownChange])

  if (!shown) return null
  if (!settled) {
    return <Skeleton className="h-40 w-full rounded-lg" />
  }
  const next = quiet ? undefined : steps.find((step) => !step.done)

  const where: Record<StepId, string> = {
    model: paths.settings(workspace.slug, 'models'),
    source: paths.sources(workspace.slug),
    invite: paths.people(workspace.slug),
    twoStep: paths.security,
    agent: paths.connectAgent(workspace.slug),
  }

  return (
    <section aria-labelledby="checklist-title" className="rounded-lg border border-border">
      <header className="flex items-baseline justify-between gap-4 border-b border-border px-5 py-3.5">
        <h2 id="checklist-title" className="font-display text-xl font-semibold tracking-heading">
          {t('checklist.title')}
        </h2>
        <div className="flex items-center gap-3">
          <span className="text-sm text-fg-subtle tabular-nums">
            {t('checklist.progress', { done, total: steps.length })}
          </span>
          <Button size="sm" variant="ghost" onClick={hide}>
            {t('checklist.hide')}
          </Button>
        </div>
      </header>
      <ol>
        {steps.map((step, index) => (
          <li
            key={step.id}
            className="flex flex-wrap items-start gap-x-4 gap-y-3 border-b border-border px-5 py-4 last:border-b-0 sm:flex-nowrap"
          >
            <span
              aria-hidden
              className={cn(
                'mt-0.5 grid size-6 shrink-0 place-items-center rounded-full text-xs font-bold tabular-nums',
                step.done
                  ? 'bg-success-soft text-success-text'
                  : 'border-[1.5px] border-border-control text-fg-subtle',
              )}
            >
              {step.done ? <Check className={iconSm} /> : index + 1}
            </span>
            <div className="min-w-0 flex-1 basis-60">
              <h3
                className={cn(
                  'flex flex-wrap items-center gap-2 font-semibold',
                  step.done && 'text-fg-muted',
                )}
              >
                {t(`checklist.steps.${step.id}.title`)}
                {step.done ? <Badge tone="success">{t('checklist.done')}</Badge> : null}
              </h3>
              <p className="mt-0.5 text-fg-muted">{t(`checklist.steps.${step.id}.body`)}</p>
            </div>
            <Button
              asChild
              variant={step.done ? 'ghost' : step === next ? 'primary' : 'secondary'}
              className="ml-10 sm:ml-0"
            >
              <Link to={where[step.id]}>{t(`checklist.steps.${step.id}.action`)}</Link>
            </Button>
          </li>
        ))}
      </ol>
    </section>
  )
}
