import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation } from 'react-router'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { guestMay, isWorkspaceHome } from './access'

/**
 * What a guest sees of the app: their conversations and their profile. The
 * home of the workspace sends them to their conversations; any other address
 * shows a calm page that says it is not for guests, never an error.
 */
export function GuestGate({ slug, children }: { slug: string; children: ReactNode }) {
  const { pathname } = useLocation()
  if (isWorkspaceHome(pathname, slug)) return <Navigate to={paths.conversations(slug)} replace />
  if (guestMay(pathname, slug)) return <>{children}</>
  return <NotForGuests slug={slug} />
}

function NotForGuests({ slug }: { slug: string }) {
  const { t } = useTranslation('guests')
  usePageTitle(t('unavailable.title'))
  return (
    <Page title={t('unavailable.title')}>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('unavailable.heading')}
        description={t('unavailable.body')}
        actions={
          <Button asChild variant="primary">
            <Link to={paths.conversations(slug)}>{t('unavailable.back')}</Link>
          </Button>
        }
      />
    </Page>
  )
}
