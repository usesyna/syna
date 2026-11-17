import { useQuery } from '@tanstack/react-query'
import { ArrowRight, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { TypeIcon } from '../components/look'
import { useDatabaseContext } from '../context'
import { OPTION_TYPES } from '../model/types'
import type { Property, PropertyType, SelectOption } from '../model/types'
import { cleanOptions, OptionsSettings } from './PropertyDialog'

/**
 * Changing the type of a property: shows first how many values carry over
 * and how many would be lost, and asks for an explicit yes before losing any.
 */
export function ConvertDialog({
  prop,
  type,
  onClose,
}: {
  prop: Property
  type: PropertyType
  onClose: () => void
}) {
  const { t } = useTranslation('databases')
  const { actions } = useDatabaseContext()
  const [understood, setUnderstood] = useState(false)
  const [applying, setApplying] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // Options named here, when rows at a higher level hold values that would become options.
  const [options, setOptions] = useState<SelectOption[]>([])
  const toOptions = OPTION_TYPES.has(type) && !OPTION_TYPES.has(prop.type)
  const named = cleanOptions(options)
  const config = toOptions && named.length ? { options: named } : {}
  const preview = useQuery({
    queryKey: ['databases', 'convert-preview', prop.id, type, named],
    queryFn: () => actions.convertProperty(prop, type, config, true),
    gcTime: 0,
    staleTime: 0,
    placeholderData: (previous) => previous,
  })
  const outcome = preview.data
  const losing = (outcome?.lost ?? 0) > 0
  const naming = toOptions && (Boolean(outcome?.blocked) || options.length > 0)

  async function apply() {
    setApplying(true)
    setError(null)
    try {
      await actions.convertProperty(prop, type, config, false)
      onClose()
    } catch (failure) {
      setError(failure)
    } finally {
      setApplying(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-120 flex-col">
        <DialogHeader title={t('convert.title', { name: prop.name })} />
        <DialogBody className="min-h-0 overflow-y-auto">
          <p className="flex items-center gap-2 font-medium text-fg">
            <span className="inline-flex items-center gap-1.5">
              <TypeIcon type={prop.type} />
              {t(`types.${prop.type}`)}
            </span>
            <ArrowRight aria-hidden className="size-3.5 text-fg-subtle" />
            <span className="inline-flex items-center gap-1.5">
              <TypeIcon type={type} />
              {t(`types.${type}`)}
            </span>
          </p>
          <DialogDescription asChild>
            <div aria-live="polite">
              {preview.isPending ? (
                <div aria-busy className="grid gap-2 py-1">
                  <span className="sr-only">{t('convert.checking')}</span>
                  <Skeleton className="w-3/4" />
                  <Skeleton className="w-1/2" />
                </div>
              ) : preview.isError ? (
                <FormAlert>{errorMessage(preview.error)}</FormAlert>
              ) : outcome?.blocked && toOptions && named.length === 0 ? (
                <p>{t('convert.needsOptions')}</p>
              ) : outcome?.blocked ? (
                <FormAlert>{t('convert.blocked')}</FormAlert>
              ) : (
                <div className="space-y-2">
                  <p>{t('convert.kept', { count: outcome?.converted ?? 0 })}</p>
                  {losing ? (
                    <p className="flex items-start gap-2 text-warning-text">
                      <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
                      {t('convert.lost', { count: outcome?.lost ?? 0 })}
                    </p>
                  ) : null}
                  <p className="text-xs text-fg-subtle">{t('convert.access')}</p>
                </div>
              )}
            </div>
          </DialogDescription>
          {naming ? (
            <OptionsSettings status={type === 'status'} options={options} onChange={setOptions} />
          ) : null}
          {losing && !outcome?.blocked ? (
            <Checkbox
              checked={understood}
              onCheckedChange={(value) => setUnderstood(value === true)}
              label={t('convert.confirm', { count: outcome?.lost ?? 0 })}
              className="items-start text-sm text-fg [&>button]:mt-0.5"
            />
          ) : null}
          {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('cancel')}</Button>
          </DialogClose>
          <Button
            variant={losing ? 'destructive' : 'primary'}
            loading={applying}
            disabled={!outcome || outcome.blocked || (losing && !understood)}
            onClick={() => void apply()}
          >
            {t('convert.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
