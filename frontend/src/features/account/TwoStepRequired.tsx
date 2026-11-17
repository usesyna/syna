import { ShieldCheck } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { personalWorkspace, useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

interface TwoStepRequiredProps {
  /** The workspaces that wait for the person to turn two-step verification on. */
  names: string[]
  /** Where to come back to once it is on. Defaults to the page being shown. */
  returnTo?: string
}

/**
 * Shown inside the shell instead of an error, when a workspace asks its members for two-step
 * verification and this person has not turned it on. Other workspaces keep working.
 */
export function TwoStepRequired({ names, returnTo }: TwoStepRequiredProps) {
  const { t } = useTranslation('account')
  const location = useLocation()
  const workspaces = useMe().data?.workspaces ?? []
  const home = personalWorkspace(workspaces) ?? workspaces[0]
  const back = returnTo ?? `${location.pathname}${location.search}`
  const many = names.length > 1
  usePageTitle(t('required.pageTitle'))

  return (
    <div className="mx-auto w-full max-w-120 px-5 py-14 sm:py-20">
      <span className="grid size-11 place-items-center rounded-md bg-secondary-soft text-secondary-text">
        <ShieldCheck aria-hidden className="size-5.5" />
      </span>
      <h1 className="mt-5 font-display text-3xl leading-tight font-bold tracking-display text-balance">
        {many ? t('required.titleMany') : t('required.title', { name: names[0] ?? '' })}
      </h1>
      <p className="mt-3 text-fg-muted">
        {many ? t('required.bodyMany', { names: names.join(', ') }) : t('required.body')}
      </p>
      <ol className="mt-6 grid gap-2.5 text-sm text-fg-muted">
        {(['install', 'scan', 'save'] as const).map((step, index) => (
          <li key={step} className="flex items-baseline gap-3">
            <span
              aria-hidden
              className="grid size-5 shrink-0 translate-y-0.5 place-items-center rounded-full bg-muted text-xs font-semibold text-fg"
            >
              {index + 1}
            </span>
            {t(`required.steps.${step}`)}
          </li>
        ))}
      </ol>
      <div className="mt-8 flex flex-wrap gap-2">
        <Button asChild variant="primary" size="lg">
          <Link to={paths.enrolTwoStep(back)}>{t('required.start')}</Link>
        </Button>
        {home ? (
          <Button asChild size="lg">
            <Link to={paths.workspace(home.slug)}>{t('required.elsewhere')}</Link>
          </Button>
        ) : null}
      </div>
      <p className="mt-4 text-sm text-fg-subtle">{t('required.others')}</p>
    </div>
  )
}
