import { useMutation } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { CodeEntry } from '@/components/CodeEntry'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'

/** Thrown to the caller of a confirmed action when the person closes the dialog instead. */
export class ConfirmationCancelled extends Error {
  constructor() {
    super('The confirmation was cancelled')
    this.name = 'ConfirmationCancelled'
  }
}

export function isCancelled(error: unknown): boolean {
  return error instanceof ConfirmationCancelled
}

/** True for the refusal of a sensitive change that needs a code confirmed in the last ten minutes. */
export function needsConfirmation(error: unknown): boolean {
  return isApiError(error, 403) && error.code === 'auth.two_step_confirmation_required'
}

type Confirmed = <T>(action: () => Promise<T>) => Promise<T>

const ConfirmedContext = createContext<Confirmed | null>(null)

/**
 * Runs a request that may need a recent second step. When the API asks for one, the shared
 * dialog collects a code, confirms it, and the very same request is sent again. Without a
 * provider above it, the request simply runs.
 */
export function useConfirmed(): Confirmed {
  return useContext(ConfirmedContext) ?? ((action) => action())
}

interface Waiting {
  resolve: () => void
  reject: (error: Error) => void
}

export function TwoStepConfirmProvider({ children }: { children: ReactNode }) {
  const [waiting, setWaiting] = useState<Waiting | null>(null)

  const confirmed = useCallback<Confirmed>(async (action) => {
    try {
      return await action()
    } catch (error) {
      if (!needsConfirmation(error)) throw error
    }
    await new Promise<void>((resolve, reject) => setWaiting({ resolve, reject }))
    return action()
  }, [])

  const value = useMemo(() => confirmed, [confirmed])

  return (
    <ConfirmedContext.Provider value={value}>
      {children}
      <ConfirmationDialog waiting={waiting} onClose={() => setWaiting(null)} />
    </ConfirmedContext.Provider>
  )
}

function ConfirmationDialog({
  waiting,
  onClose,
}: {
  waiting: Waiting | null
  onClose: () => void
}) {
  return (
    <Dialog
      open={waiting !== null}
      onOpenChange={(open) => {
        if (open) return
        waiting?.reject(new ConfirmationCancelled())
        onClose()
      }}
    >
      <DialogContent>
        {waiting ? (
          <ConfirmationForm
            onConfirmed={() => {
              waiting.resolve()
              onClose()
            }}
            onCancel={() => {
              waiting.reject(new ConfirmationCancelled())
              onClose()
            }}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

function ConfirmationForm({
  onConfirmed,
  onCancel,
}: {
  onConfirmed: () => void
  onCancel: () => void
}) {
  const { t } = useTranslation('account')
  const confirm = useMutation({
    mutationFn: (code: string) =>
      unwrap(api.POST('/api/v1/auth/two-step/confirm', { body: { code } })),
    onSuccess: onConfirmed,
  })
  return (
    <>
      <DialogHeader title={t('confirm.title')} />
      <DialogBody>
        <DialogDescription>{t('confirm.body')}</DialogDescription>
        <CodeEntry
          allowRecovery
          submitLabel={t('confirm.submit')}
          pending={confirm.isPending}
          error={confirm.error}
          onSubmit={(code) => confirm.mutate(code)}
          secondary={<Button onClick={onCancel}>{t('confirm.cancel')}</Button>}
        />
      </DialogBody>
    </>
  )
}
