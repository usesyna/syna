import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useSetBlocked } from './api'

/** Takes the block away at once: there is nothing to think over. */
export function useUnblock() {
  const { t } = useTranslation('blocks')
  const notify = useToast()
  const change = useSetBlocked()
  return {
    isPending: change.isPending,
    unblock: ({ id, name }: { id: string; name: string }) =>
      change.mutate(
        { userId: id, blocked: false },
        {
          onSuccess: () => notify({ title: t('unblocked', { name }) }),
          onError: (error) =>
            notify({ tone: 'error', title: t('failed'), description: errorMessage(error) }),
        },
      ),
  }
}

/** Says what blocking does before doing it. */
export function BlockDialog({
  person,
  onClose,
}: {
  person: { id: string; name: string }
  onClose: () => void
}) {
  const { t } = useTranslation('blocks')
  const notify = useToast()
  const change = useSetBlocked()
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={t('blockNamed', { name: person.name })}
      confirmLabel={t('block')}
      destructive
      pending={change.isPending}
      error={change.error}
      onConfirm={() =>
        change.mutate(
          { userId: person.id, blocked: true },
          {
            onSuccess: () => {
              notify({ title: t('blocked', { name: person.name }) })
              onClose()
            },
          },
        )
      }
    >
      <p>{t('effect')}</p>
      <p>{t('stays')}</p>
    </ConfirmDialog>
  )
}

/** In place of what a blocked person wrote, until it is asked for. */
export function Folded({
  what,
  onShow,
  className,
}: {
  what: 'message' | 'comment'
  onShow: () => void
  className?: string
}) {
  const { t } = useTranslation('blocks')
  return (
    <p className={cn('flex flex-wrap items-baseline gap-x-2 text-sm text-fg-subtle', className)}>
      {t(what)}
      <button
        type="button"
        onClick={onShow}
        className="touch-area cursor-pointer font-semibold text-fg-muted underline decoration-border-strong underline-offset-3 hover:text-fg"
      >
        {t('show')}
      </button>
    </p>
  )
}
