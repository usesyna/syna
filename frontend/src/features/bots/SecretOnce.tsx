import { KeyRound } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { Button } from '@/components/ui/Button'

/**
 * A secret the server shows one time: a token, a signing secret. Says so, offers
 * to copy it, and leaves only when the person says they have it.
 */
export function SecretOnce({
  label,
  value,
  onDone,
  note,
}: {
  label: string
  value: string
  onDone: () => void
  note?: string
}) {
  const { t } = useTranslation('bots')
  return (
    <div role="status" className="grid gap-3 rounded-lg border border-border-strong bg-subtle p-4">
      <p className="flex items-center gap-2 text-sm font-semibold">
        <KeyRound aria-hidden className="size-4 text-secondary-text" />
        {t('secret.title')}
      </p>
      <p className="text-sm text-fg-muted">{note ?? t('secret.body')}</p>
      <CopyField label={label} value={value} />
      <div>
        <Button variant="primary" size="sm" onClick={onDone}>
          {t('secret.done')}
        </Button>
      </div>
    </div>
  )
}
