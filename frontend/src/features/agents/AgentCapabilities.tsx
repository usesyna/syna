import { useTranslation } from 'react-i18next'

const AREAS = ['knowledge', 'databases', 'whiteboards', 'conversations'] as const
const NEEDS = ['read', 'write', 'conversations'] as const

/** What an agent can do, in four areas, and which token each part needs. */
export function AgentCapabilities() {
  const { t } = useTranslation('agents')
  return (
    <details>
      <summary className="cursor-pointer font-semibold text-fg max-[760px]:py-2.5">
        {t('can.title')}
      </summary>
      <p className="mt-1 text-sm text-fg-muted">{t('can.lead')}</p>
      <dl className="mt-3 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
        {AREAS.map((area) => (
          <div key={area}>
            <dt className="font-medium text-fg">{t(`can.${area}.title`)}</dt>
            <dd className="mt-0.5 text-fg-muted">{t(`can.${area}.body`)}</dd>
          </div>
        ))}
      </dl>
      <h3 className="mt-4 text-sm font-medium text-fg">{t('can.needs.title')}</h3>
      <ul className="mt-1 grid list-disc gap-1 pl-5 text-sm text-fg-muted marker:text-fg-subtle">
        {NEEDS.map((need) => (
          <li key={need}>{t(`can.needs.${need}`)}</li>
        ))}
      </ul>
    </details>
  )
}
