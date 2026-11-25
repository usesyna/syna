import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Button } from '@/components/ui/Button'
import { AuthLayout } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'

const KNOWN = ['invalid_request', 'invalid_target', 'temporarily_unavailable'] as const
type Known = (typeof KNOWN)[number]

/**
 * A connection request Syna refused before anyone answered it. It is told here rather than
 * at the app's address: anyone can register an app, so Syna never sends the browser there
 * unasked.
 */
export function OAuthErrorPage() {
  const { t } = useTranslation('oauth')
  const [params] = useSearchParams()
  const error = params.get('error')
  const reason: Known | 'other' = KNOWN.includes(error as Known) ? (error as Known) : 'other'
  return (
    <AuthLayout
      title={t('error.title')}
      documentTitle={t('documentTitle')}
      lead={t(`error.${reason}`)}
    >
      <Button asChild variant="primary">
        <Link to={paths.root}>{t('gone.home')}</Link>
      </Button>
    </AuthLayout>
  )
}
