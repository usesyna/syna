import { ArrowLeft } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useMemoryItem } from './api'
import { itemLabel } from './describe'
import { MemoryDetail } from './MemoryDetail'

/** One memory on a page of its own: the link to share, and the phone view. */
export function MemoryPage() {
  const { t } = useTranslation('memories')
  const { itemId = '' } = useParams()
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const query = useMemoryItem(itemId)
  const item = query.data
  const notify = useToast()
  usePageTitle(t('title'), item ? itemLabel(item) || t('list.untitled') : '')

  if (!item && isApiError(query.error, 404)) return <NotFoundPage />
  return (
    <div className="mx-auto w-full max-w-(--measure) px-5 pt-6 pb-16 sm:px-0 sm:pt-10">
      <Link
        to={paths.memories(workspace.slug)}
        className="mb-6 inline-flex items-center gap-1.5 text-sm font-medium text-fg-muted hover:text-fg"
      >
        <ArrowLeft aria-hidden />
        {t('detail.back')}
      </Link>
      <MemoryDetail
        itemId={itemId}
        variant="page"
        hrefFor={(id) => paths.memory(workspace.slug, id)}
        onClose={() => void navigate(paths.memories(workspace.slug))}
        onTrashed={() => {
          notify({ title: t('detail.trashed'), description: t('detail.trashedBody') })
          void navigate(paths.memories(workspace.slug))
        }}
      />
    </div>
  )
}
