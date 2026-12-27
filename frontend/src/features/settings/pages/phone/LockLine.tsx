import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useToast } from '@/lib/toast'
import { appErrorCode, phone } from '@/lib/server'
import { Line } from '../../lines/Line'
import { Choices, Help } from '../../lines/controls'

const KEY = ['app', 'lock']

/** The lock of the app on this phone. The system asks for the face, the finger or the code. */
export function LockLine() {
  const { t } = useTranslation('settings')
  const toast = useToast()
  const queryClient = useQueryClient()
  const lock = useQuery({ queryKey: KEY, queryFn: () => phone().lock(), staleTime: 0 })
  const change = useMutation({
    mutationFn: (after: number | null) => phone().setLock(after === null ? {} : { after }),
    onSuccess: (now) => queryClient.setQueryData(KEY, now),
    onError: (error) => {
      if (appErrorCode(error) !== 'cancelled')
        toast({ tone: 'error', title: t('youPhone.lock.failed') })
    },
  })
  if (!lock.data) return <Line id="you.appLock" />
  const { after, kind, choices } = lock.data
  const when = (seconds: number) =>
    seconds === 0
      ? t('youPhone.lock.now')
      : seconds < 3600
        ? t('youPhone.lock.minutes', { count: seconds / 60 })
        : t('youPhone.lock.hours', { count: seconds / 3600 })
  const options = [
    { value: 'off', label: t('youPhone.lock.off') },
    ...choices.map((seconds) => ({ value: String(seconds), label: when(seconds) })),
  ]
  return (
    <Line id="you.appLock" value={after === null ? t('youPhone.lock.off') : when(after)}>
      <div className="grid gap-3">
        <Help>{t(kind === 'none' ? 'youPhone.lock.noCode' : `youPhone.lock.help.${kind}`)}</Help>
        <Choices
          label={t('lines.you.appLock')}
          options={options}
          value={after === null ? 'off' : String(after)}
          disabled={change.isPending || (kind === 'none' && after === null)}
          onChoose={(value) => change.mutate(value === 'off' ? null : Number(value))}
        />
      </div>
    </Line>
  )
}
