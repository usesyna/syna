import { MessageSquare } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import { useComments } from './CommentsContext'

/** The comments of the page in the top bar: how many threads are open, and the way to them. */
export function CommentsButton() {
  const { t } = useTranslation('comments')
  const comments = useComments()
  if (!comments) return null
  const count = comments.openCount
  const label = count ? t('button.labelCount', { count }) : t('button.label')
  return (
    <Tooltip content={label}>
      <Button
        variant="ghost"
        size="sm"
        aria-label={label}
        aria-haspopup="dialog"
        onClick={() => comments.setPanelOpen(true)}
        className={cn('gap-1 px-2 tabular-nums', count ? 'text-fg' : undefined)}
      >
        <MessageSquare aria-hidden />
        {count ? <span aria-hidden>{count}</span> : null}
      </Button>
    </Tooltip>
  )
}
