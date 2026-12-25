import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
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
import { FormField } from '@/components/ui/FormField'
import { useToast } from '@/lib/toast'
import { adminKeys } from './api'
import type { InstanceUser } from './api'

interface ResetTwoStepDialogProps {
  user: InstanceUser | null
  onClose: () => void
}

/**
 * Turns off the two-step verification of someone who is locked out. The administrator proves
 * who they are again first: their own password and, when they use two-step too, a code.
 */
export function ResetTwoStepDialog({ user, onClose }: ResetTwoStepDialogProps) {
  return (
    <Dialog open={user !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-130">
        {user ? <ResetForm user={user} onClose={onClose} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function ResetForm({ user, onClose }: { user: InstanceUser; onClose: () => void }) {
  const { t } = useTranslation('admin')
  const { t: tSettings } = useTranslation('settings')
  const me = useMe().data?.user
  const queryClient = useQueryClient()
  const notify = useToast()
  const needsPassword = me?.has_password ?? true
  const needsCode = me?.two_step_enabled ?? false
  const [password, setPassword] = useState('')
  const [missing, setMissing] = useState(false)

  const reset = useMutation({
    mutationFn: (code?: string) =>
      unwrap(
        api.POST('/api/v1/instance/users/{user_id}/two-step/reset', {
          params: { path: { user_id: user.id } },
          body: { password: needsPassword ? password : undefined, code },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.allUsers })
      notify({ title: tSettings('serverAccounts.lostPhone.done', { name: user.name }) })
      onClose()
    },
  })

  function attempt(code?: string) {
    if (needsPassword && !password) {
      setMissing(true)
      return
    }
    reset.mutate(code)
  }

  const passwordField = needsPassword ? (
    <FormField
      label={t('users.resetTwoStep.password')}
      help={t('users.resetTwoStep.passwordHelp')}
      error={missing && !password ? t('users.resetTwoStep.passwordRequired') : undefined}
    >
      <PasswordInput
        autoFocus
        autoComplete="current-password"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
      />
    </FormField>
  ) : null

  return (
    <>
      <DialogHeader title={tSettings('serverAccounts.lostPhone.title', { name: user.name })} />
      <DialogBody className="space-y-3">
        <DialogDescription>{tSettings('serverAccounts.lostPhone.body')}</DialogDescription>
        {needsCode ? (
          <CodeEntry
            allowRecovery
            destructive
            autoFocus={false}
            submitLabel={tSettings('serverAccounts.lostPhone.confirm')}
            pending={reset.isPending}
            error={reset.error}
            before={passwordField}
            help={t('users.resetTwoStep.codeHelp')}
            onSubmit={attempt}
            secondary={<Button onClick={onClose}>{tSettings('page.keep')}</Button>}
          />
        ) : (
          <form
            noValidate
            className="grid gap-4"
            onSubmit={(event: FormEvent) => {
              event.preventDefault()
              attempt()
            }}
          >
            {reset.isError ? <FormAlert>{errorMessage(reset.error)}</FormAlert> : null}
            {passwordField}
            <DialogFooter className="-mx-5 -mb-5 mt-1">
              <DialogClose asChild>
                <Button>{tSettings('page.keep')}</Button>
              </DialogClose>
              <Button type="submit" variant="destructive" loading={reset.isPending}>
                {tSettings('serverAccounts.lostPhone.confirm')}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogBody>
    </>
  )
}
