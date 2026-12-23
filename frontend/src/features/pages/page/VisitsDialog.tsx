import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { useMembers } from '@/features/people/api'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { fullDate, timeAgo } from '../time'

/** Tells the server that the person opened the page; a failure changes nothing for them. */
export function recordVisit(pageId: string) {
  void api
    .POST('/api/v1/pages/{page_id}/visits', { params: { path: { page_id: pageId } } })
    .catch(() => undefined)
}

/** Who opened the page and when last, for the people who can edit it. */
export function VisitsDialog({
  workspaceId,
  pageId,
  onClose,
}: {
  workspaceId: string
  pageId: string
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('pages')
  const members = useMembers(workspaceId)
  const seen = useQuery({
    queryKey: ['pages', 'visits', pageId] as const,
    queryFn: () =>
      unwrap(api.GET('/api/v1/pages/{page_id}/visits', { params: { path: { page_id: pageId } } })),
    staleTime: 0,
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <DialogHeader title={t('visits.title')} />
        <DialogBody className="grid gap-3">
          {seen.isPending || members.isPending ? (
            <ListLoading rows={3} />
          ) : seen.isError ? (
            <LoadError
              error={seen.error}
              onRetry={() => void seen.refetch()}
              className="p-0 sm:p-0"
            />
          ) : (
            <>
              <p>
                {t('visits.people', { count: seen.data.people })},{' '}
                {t('visits.times', { count: seen.data.visits })}
              </p>
              <ul className="max-h-80 divide-y divide-border overflow-y-auto">
                {seen.data.visitors.map((visitor) => {
                  const name =
                    members.data?.find((member) => member.user_id === visitor.user_id)?.name ??
                    t('visits.gone')
                  return (
                    <li key={visitor.user_id} className="flex items-center gap-2.5 py-2">
                      <Avatar name={name} userId={visitor.user_id} decorative />
                      <span className="min-w-0 flex-1 truncate text-fg">{name}</span>
                      <time
                        dateTime={visitor.last_at}
                        title={fullDate(visitor.last_at, i18n.language)}
                        className="text-sm"
                      >
                        {timeAgo(visitor.last_at, i18n.language)}
                      </time>
                    </li>
                  )
                })}
              </ul>
              <p className="text-sm text-fg-subtle">{t('visits.help')}</p>
            </>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
