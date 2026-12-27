import { CloudOff } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { cn } from '@/lib/cn'

interface LoadErrorProps {
  error: unknown
  /** What could not be loaded, when it is worth saying. */
  title?: string
  onRetry?: () => void
  className?: string
}

/** Something could not be loaded: says why and offers to try again. */
export function LoadError({ error, title, onRetry, className }: LoadErrorProps) {
  const { t } = useTranslation()
  return (
    <div role="alert" className={cn('p-6 sm:p-10', className)}>
      <EmptyState
        icon={CloudOff}
        titleAs="h2"
        title={title ?? t('load.title')}
        description={errorMessage(error)}
        actions={
          onRetry ? (
            <Button variant="primary" onClick={onRetry}>
              {t('load.retry')}
            </Button>
          ) : undefined
        }
      />
    </div>
  )
}
