import { useMutation } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { AuthLayout } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'

/**
 * Where the link at the bottom of a notification e-mail leads. The link holds a
 * signed token, so opening it is the request: the e-mails are switched off and
 * the page says so. Everything else stays as the person set it.
 */
export function UnsubscribePage() {
  const { t } = useTranslation('notifications')
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const started = useRef(false)
  const unsubscribe = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/api/v1/notifications/email/unsubscribe', { params: { query: { token } } })),
  })

  useEffect(() => {
    if (!token || started.current) return
    started.current = true
    unsubscribe.mutate()
    // Once per visit: the token is the whole request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token])

  const missing = !token
  const failed = missing || unsubscribe.isError
  return (
    <AuthLayout
      documentTitle={t('unsubscribe.documentTitle')}
      title={
        failed
          ? t('unsubscribe.failedTitle')
          : unsubscribe.isSuccess
            ? t('unsubscribe.doneTitle')
            : t('unsubscribe.workingTitle')
      }
      lead={
        failed
          ? t('unsubscribe.failedBody')
          : unsubscribe.isSuccess
            ? t('unsubscribe.doneBody')
            : undefined
      }
    >
      {unsubscribe.isSuccess ? (
        <div className="grid gap-4">
          <p className="text-sm text-fg-muted">{t('unsubscribe.stillOn')}</p>
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="primary">
              <Link to={paths.notificationSettings}>{t('unsubscribe.settings')}</Link>
            </Button>
            <Button asChild variant="ghost">
              <Link to={paths.root}>{t('unsubscribe.home')}</Link>
            </Button>
          </div>
        </div>
      ) : failed ? (
        <div className="grid gap-4">
          {unsubscribe.isError ? <FormAlert>{errorMessage(unsubscribe.error)}</FormAlert> : null}
          <div className="flex flex-wrap gap-2">
            {!missing ? (
              <Button variant="primary" onClick={() => unsubscribe.mutate()}>
                {t('unsubscribe.retry')}
              </Button>
            ) : null}
            <Button asChild variant={missing ? 'primary' : 'ghost'}>
              <Link to={paths.notificationSettings}>{t('unsubscribe.settings')}</Link>
            </Button>
          </div>
        </div>
      ) : (
        <div aria-busy className="grid gap-2">
          <Skeleton className="w-3/4" />
          <Skeleton className="w-1/2" />
        </div>
      )}
    </AuthLayout>
  )
}
