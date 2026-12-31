import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { automationPaths } from '@/features/automations/paths'

/** Scripts and rules nothing translates. */
const MADE_AGAIN = new Set(['automation.rules', 'automation.scripts'])

/** For what has to be made again here by hand: where that is done. */
export function MadeAgain({ code, slug }: { code: string | null; slug: string }) {
  const { t } = useTranslation('atlassianImport')
  if (!code || !MADE_AGAIN.has(code)) return null
  return (
    <>
      {'. '}
      <Link
        to={automationPaths.home(slug)}
        className="rounded-xs text-secondary-text underline focus-visible:shadow-focus focus-visible:outline-none"
      >
        {t('madeAgain')}
      </Link>
    </>
  )
}
