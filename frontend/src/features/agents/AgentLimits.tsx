import { useTranslation } from 'react-i18next'

/** What an agent can never do, said plainly, what is recorded, and that what it reads is untrusted. */
export function AgentLimits() {
  const { t } = useTranslation('agents')
  return (
    <details>
      <summary className="cursor-pointer font-semibold text-fg max-[760px]:py-2.5">
        {t('limits.title')}
      </summary>
      <ul className="mt-2 grid list-disc gap-1.5 pl-5 text-sm text-fg-muted marker:text-fg-subtle">
        <li>{t('limits.beyond')}</li>
        <li>{t('limits.audience')}</li>
        <li>{t('limits.tokens')}</li>
      </ul>
      <p className="mt-3 text-sm text-fg-muted">
        {t('limits.scheduled')} {t('limits.audit')}
      </p>
      <p className="mt-3 text-sm text-fg-muted">{t('limits.untrusted')}</p>
      <p className="mt-3 text-sm text-fg-muted">{t('limits.revoke')}</p>
    </details>
  )
}
