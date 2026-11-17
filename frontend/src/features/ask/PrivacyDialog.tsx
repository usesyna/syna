import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { usePreferences, useSetPreferences } from './api'

/** What stays private, and the one choice about what is shared without a name. */
export function PrivacyDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('ask')
  const notify = useToast()
  const preferences = usePreferences()
  const save = useSetPreferences()
  const checked = save.isPending ? save.variables : preferences.data?.log_questions

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        <DialogHeader title={t('privacy.title')} />
        <DialogBody className="space-y-4">
          <DialogDescription>{t('privacy.private')}</DialogDescription>
          <div className="rounded-md border border-border p-3.5">
            {preferences.isPending ? (
              <Skeleton className="w-2/3" />
            ) : (
              <Switch
                checked={checked ?? true}
                disabled={preferences.isError}
                onCheckedChange={(value) =>
                  save.mutate(value, {
                    onError: (error) =>
                      notify({
                        tone: 'error',
                        title: t('privacy.failed'),
                        description: errorMessage(error),
                      }),
                  })
                }
                label={<span className="font-semibold text-fg">{t('privacy.logLabel')}</span>}
              />
            )}
            <p className="mt-1.5 pl-10 text-sm">{t('privacy.logHelp')}</p>
          </div>
          <p className="text-sm">{t('privacy.never')}</p>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
