import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'

import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { isCancelled } from '@/features/account/confirmation'
import { touch } from '../pieces'
import { Copyable } from './Copyable'
import { KeyFields, KeyName, KeySummary, useCreateKey, useKeyDraft } from './keys'
import type { CreatedKey } from './keys'

/** A key made by hand, for a program that cannot connect by itself. */
export function KeyDialog({ onClose }: { onClose: () => void }) {
  const [made, setMade] = useState<CreatedKey | null>(null)
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-140 flex-col"
        // The key is shown only now: a click beside the dialog must not lose it.
        onInteractOutside={(event) => {
          if (made) event.preventDefault()
        }}
      >
        {made ? <Made made={made} /> : <Form onCreated={setMade} />}
      </DialogContent>
    </Dialog>
  )
}

function Form({ onCreated }: { onCreated: (made: CreatedKey) => void }) {
  const { t } = useTranslation('settings')
  const draft = useKeyDraft()
  const create = useCreateKey(onCreated)
  function submit(event: FormEvent) {
    event.preventDefault()
    draft.setTold(true)
    if (draft.name.trim() && draft.reaches) create.mutate(draft.body())
  }
  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader title={t('youApps.key.title')} />
      <DialogDescription className="sr-only">{t('youApps.key.value')}</DialogDescription>
      <DialogBody className="grid min-h-0 gap-5 space-y-0 overflow-y-auto">
        <KeyName draft={draft} autoFocus />
        <KeyFields draft={draft} />
      </DialogBody>
      <KeySummary draft={draft} />
      {create.isError && !isCancelled(create.error) ? (
        <div className="px-5 pb-3">
          <FormAlert>{errorMessage(create.error)}</FormAlert>
        </div>
      ) : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button className={touch}>{t('page.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" className={touch} loading={create.isPending}>
          {t('youApps.key.make')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function Made({ made }: { made: CreatedKey }) {
  const { t } = useTranslation('settings')
  return (
    <>
      <DialogHeader title={t('youApps.key.ready', { name: made.name })} closable={false} />
      <DialogBody className="space-y-3">
        <DialogDescription>{t('youApps.key.copyNow')}</DialogDescription>
        <Copyable value={made.token} label={t('youApps.key.secret')} />
        <p className="text-sm">{t('youApps.key.usage')}</p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="primary" className={touch}>
            {t('page.done')}
          </Button>
        </DialogClose>
      </DialogFooter>
    </>
  )
}
