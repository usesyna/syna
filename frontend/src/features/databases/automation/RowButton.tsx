import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Play } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'
import type { Property } from '../model/types'
import { rowAutomationHistoryKey } from './api'

export function RowButton({
  rowId,
  property,
  enabled,
}: {
  rowId: string
  property: Property
  enabled: boolean
}) {
  const { t } = useTranslation('databases')
  const notify = useToast()
  const client = useQueryClient()
  const click = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/database-rows/{row_id}/buttons/{property_id}/click', {
          params: { path: { row_id: rowId, property_id: property.id } },
        }),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: rowAutomationHistoryKey(rowId) }),
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
  })
  const label =
    typeof property.config.label === 'string' && property.config.label.trim()
      ? property.config.label
      : property.name
  return (
    <Button
      size="xs"
      variant="secondary"
      disabled={!enabled}
      loading={click.isPending}
      className="max-w-full"
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation()
        click.mutate()
      }}
    >
      {click.isSuccess ? (
        <Check aria-hidden className="size-3 shrink-0" />
      ) : (
        <Play aria-hidden className="size-3 shrink-0" />
      )}
      <span className="truncate">{label}</span>
      {click.isSuccess && (
        <span role="status" className="sr-only">
          {t('automation.buttonSent')}
        </span>
      )}
    </Button>
  )
}
