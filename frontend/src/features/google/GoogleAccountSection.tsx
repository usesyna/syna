import { CircleCheck } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { errorMessage } from '@/api/errors'
import { hasCapability, useInstance } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { AccountSection } from '@/features/account/Section'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useDisconnectGoogle, useGoogleAccount } from './api'
import type { GoogleAccount } from './api'
import { googleConnectUrl } from './links'

/** The person's Google account, in their profile: shown where the server offers Google. */
export function GoogleAccountSection() {
  const { t } = useTranslation('google')
  const instance = useInstance()
  const available = hasCapability(instance.data, 'google_sign_in')
  const account = useGoogleAccount()
  // Without Google on the server, an account connected before can still be disconnected.
  if (!available && !account.data?.connected) return null
  return (
    <AccountSection title={t('section.title')} lead={t('section.lead')}>
      {account.isPending ? (
        <Skeleton className="h-9 max-w-96 rounded-sm" />
      ) : account.isError ? (
        <FormAlert>{errorMessage(account.error)}</FormAlert>
      ) : (
        <GoogleAccountState account={account.data} available={available} />
      )}
    </AccountSection>
  )
}

function GoogleAccountState({
  account,
  available,
}: {
  account: GoogleAccount
  available: boolean
}) {
  const { t, i18n } = useTranslation('google')
  const { pathname } = useLocation()
  const notify = useToast()
  const disconnect = useDisconnectGoogle()

  if (!account.connected) {
    return (
      <div className="grid max-w-96 gap-4">
        <p className="text-sm text-fg-muted">{t('section.notConnected')}</p>
        <div>
          <Button asChild variant="primary">
            <a href={googleConnectUrl(pathname)}>{t('section.connect')}</a>
          </Button>
        </div>
        <p className="text-xs text-fg-subtle">{t('section.privacy')}</p>
      </div>
    )
  }

  return (
    <div className="grid max-w-96 gap-4">
      {disconnect.isError ? <FormAlert>{errorMessage(disconnect.error)}</FormAlert> : null}
      <div className="flex items-start gap-3">
        <CircleCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-success" />
        <div className="grid min-w-0 gap-1">
          <p className="font-semibold break-all text-fg">{account.email}</p>
          <p className="text-sm text-fg-muted">
            {account.connected_at
              ? t('section.since', { date: formatDate(account.connected_at, i18n.language) })
              : t('section.connected')}
          </p>
          {account.meet ? <p className="text-sm text-fg-muted">{t('section.meet')}</p> : null}
        </div>
      </div>
      <p className="text-xs text-fg-subtle">{t('section.privacy')}</p>
      <div className="flex flex-wrap gap-2">
        {available ? (
          <Button asChild>
            <a href={googleConnectUrl(pathname)}>{t('section.reconnect')}</a>
          </Button>
        ) : null}
        <Button
          variant="ghost"
          loading={disconnect.isPending}
          onClick={() =>
            disconnect.mutate(undefined, {
              onSuccess: () => notify({ title: t('section.disconnected') }),
            })
          }
        >
          {t('section.disconnect')}
        </Button>
      </div>
    </div>
  )
}
