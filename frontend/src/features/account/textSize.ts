import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useMe } from '@/api/hooks'
import { applyTextSize, DEFAULT_TEXT_SIZE } from '@/lib/textSize'
import type { TextSize } from '@/lib/textSize'
import { useToast } from '@/lib/toast'

/**
 * Applies the text size saved in the account when it arrives or changes, so it is the same
 * on every device; the inline script of index.html already set the one of the last visit.
 */
export function useSyncTextSize(): void {
  const saved = useMe().data?.user.text_size
  useEffect(() => {
    if (saved) applyTextSize(saved)
  }, [saved])
}

/** The text size and a way to change it: the page follows at once, the account keeps it. */
export function useTextSize(): [TextSize, (size: TextSize) => void] {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const saved = useMe().data?.user.text_size ?? DEFAULT_TEXT_SIZE
  const save = useMutation({
    mutationFn: (textSize: TextSize) =>
      unwrap(api.PATCH('/api/v1/auth/me', { body: { text_size: textSize } })),
    onSuccess: (me) => queryClient.setQueryData(queryKeys.me, me),
    onError: (error) => {
      applyTextSize(saved)
      notify({ tone: 'error', title: t('textSize.notSaved'), description: errorMessage(error) })
    },
  })
  const choose = (size: TextSize) => {
    applyTextSize(size)
    save.mutate(size)
  }
  return [save.isPending ? save.variables : saved, choose]
}
