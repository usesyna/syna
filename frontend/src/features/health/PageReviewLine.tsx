import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { DotSeparator } from '@/components/ui/Citation'
import { timeAgo } from '@/features/pages/time'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useMarkReviewed, usePageReview } from './api'

interface PageReviewLineProps {
  pageId: string
  /** Editors can confirm the page is still accurate. */
  canEdit: boolean
}

/**
 * Part of the meta line of a page: "Reviewed on 3 Mar by Ada", and for editors a quiet way to
 * confirm the page is still accurate. Readers of a page nobody reviewed see nothing.
 */
export function PageReviewLine({ pageId, canEdit }: PageReviewLineProps) {
  const { t, i18n } = useTranslation('health')
  const review = usePageReview(pageId)
  const mark = useMarkReviewed()
  const notify = useToast()
  const data = review.data
  if (!data) return null
  if (!data.reviewed_at && !canEdit) return null

  const action = canEdit ? (
    <button
      type="button"
      disabled={mark.isPending}
      onClick={() =>
        mark.mutate(pageId, {
          onSuccess: () => notify({ title: t('line.done') }),
          onError: (error) =>
            notify({ tone: 'error', title: t('line.failed'), description: errorMessage(error) }),
        })
      }
      className={cn(
        'cursor-pointer rounded-xs font-medium text-secondary-text underline-offset-2',
        'hover:underline focus-visible:shadow-focus focus-visible:outline-none disabled:opacity-60',
      )}
    >
      {t('line.mark')}
    </button>
  ) : null

  return (
    <>
      <DotSeparator className="mx-1.5 align-middle" />
      {data.reviewed_at ? (
        <>
          <span title={formatDate(data.reviewed_at, i18n.language)}>
            {data.reviewed_by_name
              ? t('line.reviewedBy', {
                  time: timeAgo(data.reviewed_at, i18n.language),
                  name: data.reviewed_by_name,
                })
              : t('line.reviewed', { time: timeAgo(data.reviewed_at, i18n.language) })}
          </span>
          {action ? <> · {action}</> : null}
        </>
      ) : (
        <>
          <span>{t('line.never')}</span> · {action}
        </>
      )}
    </>
  )
}
