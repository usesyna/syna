import { useTranslation } from 'react-i18next'
import { AddressField } from '@/features/capture/AddressField'
import {
  useConnectionCaptureAddress,
  useRenewConnectionCaptureAddress,
} from '@/features/capture/api'
import type { Connection } from './api'

/** The connector whose connections are workspace capture addresses. */
export const CAPTURE_CONNECTOR = 'email'

/** The private address of an e-mail connection, for who manages it: copy it, or replace it. */
export function CaptureAddressSection({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const address = useConnectionCaptureAddress(connection.id)
  const renew = useRenewConnectionCaptureAddress(connection.id)
  return (
    <section aria-labelledby="capture-address-title" className="grid gap-3">
      <div>
        <h2
          id="capture-address-title"
          className="font-display text-lg font-semibold tracking-heading"
        >
          {t('detail.captureAddress.title')}
        </h2>
        <p className="mt-0.5 max-w-(--measure) text-sm text-fg-muted">
          {t('detail.captureAddress.lead')}
        </p>
      </div>
      <AddressField
        query={address}
        renew={renew}
        replaceBody={t('detail.captureAddress.replaceBody')}
      />
    </section>
  )
}
