import { SearchX } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { paths } from '@/lib/paths'
import { usePageTitle } from './WorkspaceContext'

interface NotFoundPageProps {
  /** Outside the app shell, on a page of its own. */
  standalone?: boolean
  /** The workspace in the link does not exist or is not reachable. */
  workspace?: boolean
}

export function NotFoundPage({ standalone = false, workspace = false }: NotFoundPageProps) {
  const { t } = useTranslation('shell')
  usePageTitle(t('notFound.title'))
  const content = (
    <EmptyState
      icon={SearchX}
      titleAs="h2"
      title={t('notFound.title')}
      description={workspace ? t('notFound.workspace') : t('notFound.description')}
      actions={
        <Button asChild variant="primary">
          <Link to={paths.root}>{t('notFound.home')}</Link>
        </Button>
      }
    />
  )
  if (!standalone) return <div className="px-5 py-10 sm:px-12">{content}</div>
  return (
    <main className="canvas-ambient grid min-h-dvh place-items-center p-6">
      <div className="paper w-full max-w-110 rounded-xl p-8">{content}</div>
    </main>
  )
}
