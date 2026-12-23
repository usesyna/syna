import { Lock, LockOpen } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { DropdownMenuItem } from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { useToast } from '@/lib/toast'
import { useLockPage, type PageOut } from '../api'

function useSetLocked(page: PageOut) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const lock = useLockPage()
  const set = (locked: boolean) =>
    lock.mutate(
      { pageId: page.id, locked },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('lock.failed'), description: errorMessage(error) }),
      },
    )
  return { set, pending: lock.isPending }
}

/** Locks the page, or unlocks it, from its menu. */
export function PageLockItem({ page }: { page: PageOut }) {
  const { t } = useTranslation('pages')
  const { set } = useSetLocked(page)
  const locked = Boolean(page.locked_at)
  return (
    <DropdownMenuItem
      icon={locked ? <LockOpen aria-hidden /> : <Lock aria-hidden />}
      onSelect={() => set(!locked)}
    >
      {t(locked ? 'lock.unlock' : 'lock.lock')}
    </DropdownMenuItem>
  )
}

/** Says that the page is locked, and lets who edits it unlock it. */
export function LockedStrip({ page, canUnlock }: { page: PageOut; canUnlock: boolean }) {
  const { t } = useTranslation('pages')
  const { set, pending } = useSetLocked(page)
  return (
    <div
      role="status"
      className="mt-4 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-muted"
    >
      <Lock aria-hidden className={iconSm} />
      <span>{t('lock.locked')}</span>
      {canUnlock ? (
        <Button size="xs" variant="ghost" loading={pending} onClick={() => set(false)}>
          {t('lock.unlock')}
        </Button>
      ) : null}
    </div>
  )
}
