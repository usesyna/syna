import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation } from 'react-router'
import { useWorkspaces } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { AskForAccess } from '@/features/accessRequests/AskForAccess'
import { useSharedWithMe } from '@/features/grants/api'
import { sharedPath } from '@/features/grants/paths'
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
  return <SharedOrNot slug={slug} pageId={/\/pages\/([0-9a-f-]{36})$/.exec(pathname)?.[1]} />
}

/** The address of a page as the team writes it: it opens when the page was shared with them. */
function SharedOrNot({ slug, pageId }: { slug: string; pageId: string | undefined }) {
  const shared = useSharedWithMe()
  const workspaces = useWorkspaces()
  if (pageId && shared.isPending) return null
  const found = shared.data?.find((item) => item.page_id === pageId)
  const at = workspaces.find((item) => item.id === found?.workspace_id)
  if (found && at) return <Navigate to={sharedPath(at.slug, found.id)} replace />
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
          <AskForAccess>
            <Button asChild variant="ghost">
              <Link to={paths.conversations(slug)}>{t('unavailable.back')}</Link>
            </Button>
          </AskForAccess>
        }
      />
    </Page>
  )
}
