import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'
import { makeInstanceConnection, storeConnection } from './api'
import type { Connection } from './api'

/**
 * For an instance admin who manages a shared source: make it a source for the whole
 * instance, on request only. What it imported stays where it is.
 */
export function MakeInstanceSection({ connection }: { connection: Connection }) {
  const { t } = useTranslation('sources')
  const me = useMe()
  const notify = useToast()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const make = useMutation({
    mutationFn: () => makeInstanceConnection(connection.id),
    onSuccess: (saved) => {
      storeConnection(queryClient, saved)
      void queryClient.invalidateQueries({ queryKey: ['connections'] })
      notify({ title: t('makeInstance.done') })
      setOpen(false)
    },
  })
  if (connection.scope !== 'shared' || !me.data?.user.is_instance_admin) return null
  return (
    <section className="max-w-(--measure)">
      <h2 className="font-display text-lg font-semibold tracking-heading">
        {t('makeInstance.title')}
      </h2>
      <p className="mt-0.5 mb-4 text-sm text-fg-muted">{t('makeInstance.lead')}</p>
      <Button
        size="sm"
        onClick={() => {
          make.reset()
          setOpen(true)
        }}
      >
        {t('makeInstance.action')}
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(value) => {
          if (!make.isPending) setOpen(value)
        }}
        title={t('makeInstance.confirmTitle')}
        confirmLabel={t('makeInstance.confirm')}
        onConfirm={() => make.mutate()}
        pending={make.isPending}
        error={make.error}
      >
        <p>{t('makeInstance.confirmBody')}</p>
        <p>{t('makeInstance.confirmNote')}</p>
      </ConfirmDialog>
    </section>
  )
}
