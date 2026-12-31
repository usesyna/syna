import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Checkbox } from '@/components/ui/Checkbox'
import { formatNumber } from '@/lib/format'
import type { Analysis } from './api'
import { headingClasses } from './model'

/** Of a backup that names people and does not say who had left: only who knows that server can
 * say that they all could still log in. Until then none of them comes in. */
export function StillActive({
  people,
  onSay,
}: {
  people: NonNullable<Analysis['unsaid_people']>
  onSay: (active: boolean) => void
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const id = useId()
  const number = (value: number) => formatNumber(value, i18n.language)
  return (
    <section aria-labelledby={id} className="grid max-w-(--measure) gap-3">
      <div className="grid gap-1">
        <h2 id={id} className={headingClasses}>
          {t('active.title')}
        </h2>
        <p className="text-sm text-fg-muted">
          {t('active.help', { count: people.total, formatted: number(people.total) })}{' '}
          {t('active.known', {
            count: people.with_account,
            formatted: number(people.with_account),
          })}
        </p>
      </div>
      <Checkbox
        className="items-start"
        checked={people.active}
        onCheckedChange={(checked) => onSay(checked === true)}
        label={<span className="text-sm">{t('active.all')}</span>}
      />
      <p role="status" className="text-sm text-fg-muted">
        {t(people.active ? 'active.on' : 'active.off')}
      </p>
    </section>
  )
}
