import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
import { paths } from '@/lib/paths'

/** What an agent can never do, said plainly, what is recorded, and that what it reads is untrusted. */
export function AgentLimits() {
  const { t } = useTranslation('agents')
  return (
    <section aria-labelledby="agent-limits" className="paper rounded-lg px-5 py-4">
      <h2 id="agent-limits" className="font-display text-lg font-semibold tracking-heading">
        {t('limits.title')}
      </h2>
      <ul className="mt-2 grid list-disc gap-1.5 pl-5 text-sm text-fg-muted marker:text-fg-subtle">
        <li>{t('limits.beyond')}</li>
        <li>{t('limits.audience')}</li>
        <li>{t('limits.tokens')}</li>
      </ul>
      <p className="mt-3 text-sm text-fg-muted">
        {t('limits.scheduled')} {t('limits.audit')}
      </p>
      <p className="mt-3 text-sm text-fg-muted">{t('limits.untrusted')}</p>
      <p className="mt-3 text-sm text-fg-muted">
        {t('limits.revoke')}{' '}
        <Link
          to={paths.tokens}
          className="font-medium text-secondary-text underline underline-offset-2"
        >
          {t('limits.manage')}
        </Link>
      </p>
    </section>
  )
}
