import { SearchX } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { AskForAccess } from '@/features/accessRequests/AskForAccess'
import { paths } from '@/lib/paths'
import { usePageTitle } from './WorkspaceContext'

interface NotFoundPageProps {
  /** Outside the app shell, on a page of its own. */
  standalone?: boolean
}

/** One page for what does not exist and for what its reader cannot open: it never says which. */
export function NotFoundPage({ standalone = false }: NotFoundPageProps) {
  const { t } = useTranslation('shell')
  const me = useMe()
  usePageTitle(t('notFound.title'))
  const home = (
    <Button asChild variant="ghost">
      <Link to={paths.root}>{t('notFound.home')}</Link>
    </Button>
  )
  const content = (
    <EmptyState
      icon={SearchX}
      titleAs="h2"
      title={t('notFound.title')}
      description={t('notFound.description')}
      actions={me.data ? <AskForAccess>{home}</AskForAccess> : home}
    />
  )
  if (!standalone)
    return <div className="mx-auto w-full max-w-200 px-5 py-10 sm:px-10">{content}</div>
  return (
    <main className="canvas-ambient grid min-h-dvh place-items-center p-6">
      <div className="paper w-full max-w-110 rounded-xl p-8">{content}</div>
    </main>
  )
}
