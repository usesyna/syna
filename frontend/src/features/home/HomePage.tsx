import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useDefaultProject, useMe } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useHasPages } from '@/features/pages/ProjectPages'
import { useInvites, useMembers } from '@/features/people/api'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { buildChecklist } from './checklist'
import type { Step } from './checklist'

export function HomePage() {
  const { t } = useTranslation('home')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const me = useMe().data
  const isPersonal = workspace.kind === 'personal'
  const canInvite = !isPersonal && isAdminRole(workspace.role)
  const members = useMembers(workspace.id, canInvite)
  const invites = useInvites(workspace.id, canInvite)
  const project = useDefaultProject(workspace.id)
  const hasPages = useHasPages(workspace.id)
  usePageTitle(t('title'))

  const firstName = me?.user.name.split(/\s+/)[0] ?? ''
  const lead = isPersonal
    ? t('leadPersonal')
    : canInvite
      ? t('leadCompany', { workspace: label })
      : t('leadMember', { workspace: label })

  const loading = canInvite && (members.isPending || invites.isPending)
  const steps = buildChecklist({
    kind: workspace.kind,
    canInvite,
    memberCount: members.data?.length,
    pendingInvites: invites.data?.length,
    hasPages,
  })
  const done = steps.filter((step) => step.done).length
  // One primary action: the first step still open.
  const next = steps.find((step) => !step.done)

  const link = (step: Step): { href?: string; label: string } => {
    switch (step.id) {
      case 'invite':
        return { href: paths.people(workspace.slug), label: t('steps.invite.action') }
      case 'source':
        return { href: paths.sources(workspace.slug), label: t('steps.source.action') }
      case 'page':
        return {
          href: project ? paths.project(workspace.slug, project.slug) : undefined,
          label: t('steps.page.action', { project: project?.name ?? '' }),
        }
      case 'ask':
        return { href: paths.ask(workspace.slug), label: t('steps.ask.action') }
    }
  }

  return (
    <Page title={t('welcome', { name: firstName })} lead={lead}>
      <section aria-labelledby="checklist-title" className="rounded-lg border border-border">
        <header className="flex items-baseline justify-between gap-4 border-b border-border px-5 py-3.5">
          <h2 id="checklist-title" className="font-display text-xl font-semibold tracking-heading">
            {t('checklist')}
          </h2>
          {loading ? (
            <Skeleton className="w-20" />
          ) : (
            <span className="text-sm text-fg-subtle tabular-nums">
              {t('progress', { done, total: steps.length })}
            </span>
          )}
        </header>
        <ol>
          {steps.map((step, index) => {
            const action = link(step)
            const body =
              step.id === 'page' && isPersonal
                ? t('steps.page.bodyPersonal')
                : t(`steps.${step.id}.body`)
            return (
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
                    {t(`steps.${step.id}.title`)}
                    {step.done ? <Badge tone="success">{t('done')}</Badge> : null}
                  </h3>
                  <p className="mt-0.5 text-fg-muted">{body}</p>
                </div>
                {action.href ? (
                  <Button
                    asChild
                    variant={step.done ? 'ghost' : step === next ? 'primary' : 'secondary'}
                    className="ml-10 sm:ml-0"
                  >
                    <Link to={action.href}>{action.label}</Link>
                  </Button>
                ) : (
                  <Skeleton className="ml-10 h-(--control-md) w-28 sm:ml-0" />
                )}
              </li>
            )
          })}
        </ol>
      </section>
    </Page>
  )
}
