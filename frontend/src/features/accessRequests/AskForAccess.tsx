import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { useAskForAccess } from './api'

const NOTE_MAX = 500

/**
 * Asks for what is at this address. It says the same whether the thing exists or not, before
 * and after: nothing here may tell one from the other. The children are the other way out.
 */
export function AskForAccess({ children }: { children?: ReactNode }) {
  const { pathname } = useLocation()
  // Another address is another question.
  return (
    <Asking key={pathname} path={pathname}>
      {children}
    </Asking>
  )
}

function Asking({ path, children }: { path: string; children?: ReactNode }) {
  const { t } = useTranslation('accessRequests')
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const ask = useAskForAccess()

  if (ask.isSuccess)
    return (
      <>
        <p role="status" className="max-w-[48ch] text-sm text-fg-muted">
          <b className="font-semibold text-fg">{t('ask.sent')}</b> {t('ask.after')}
        </p>
        {children}
      </>
    )
  if (!open)
    return (
      <>
        <Button onClick={() => setOpen(true)}>{t('ask.open')}</Button>
        {children}
      </>
    )
  return (
    <form
      className="grid w-full max-w-110 gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        if (!ask.isPending) ask.mutate({ path, note: note.trim() || null })
      }}
    >
      <FormField label={t('ask.note')} help={t('ask.noteHelp')}>
        <Textarea
          autoFocus
          rows={3}
          maxLength={NOTE_MAX}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </FormField>
      {ask.error ? <FormAlert>{errorMessage(ask.error)}</FormAlert> : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" loading={ask.isPending}>
          {t('ask.send')}
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)}>
          {t('ask.cancel')}
        </Button>
      </div>
    </form>
  )
}
