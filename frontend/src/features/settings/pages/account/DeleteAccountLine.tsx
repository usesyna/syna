import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, isApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { PasswordAndCode } from '@/features/account/TwoStepDialogs'
import { ssoStartUrl } from '@/features/auth/sso'
import { paths, settingsPaths } from '@/lib/paths'
import { appServer, servers } from '@/lib/server'
import { ActionLine } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { touch } from '../pieces'

/** Where a new sign-in comes back to: the page with the dialog open. */
const BACK = `${settingsPaths.you('security')}?delete=1`

/** The last thing of the account: deleting it, by oneself and at once. */
export function DeleteAccountLine({ start }: { start: boolean }) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(start)
  return (
    <>
      <ActionLine
        id="you.deleteAccount"
        value={t('youSecurity.delete.value')}
        action={
          <Button size="sm" className={touch} onClick={() => setOpen(true)}>
            {t('youSecurity.delete.open')}
          </Button>
        }
      />
      {open ? <DeleteAccountDialog onClose={() => setOpen(false)} /> : null}
    </>
  )
}

export function DeleteAccountDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('settings')
  const plan = useQuery({
    queryKey: ['account-deletion'],
    queryFn: () => unwrap(api.GET('/api/v1/auth/me/deletion')),
    staleTime: 0,
    gcTime: 0,
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-130">
        <DialogHeader title={t('youSecurity.delete.title')} />
        {plan.isPending ? (
          <DialogBody>
            <ListLoading rows={3} />
          </DialogBody>
        ) : plan.isError ? (
          <DialogBody>
            <LoadError error={plan.error} onRetry={() => void plan.refetch()} />
          </DialogBody>
        ) : plan.data.blockers.length ? (
          <DialogBody className="space-y-4">
            <DialogDescription>{t('youSecurity.delete.notYet')}</DialogDescription>
            <ul className="grid gap-2 text-fg">
              {plan.data.blockers.map(({ reason, workspace }) => (
                <li key={`${reason}:${workspace}`} className="border-l-2 border-border-strong pl-3">
                  {t(`youSecurity.delete.blockers.${reason}`, { workspace })}
                </li>
              ))}
            </ul>
            <Button onClick={onClose}>{t('youSecurity.delete.close')}</Button>
          </DialogBody>
        ) : (
          <Confirm deleted={plan.data.deleted_workspaces} onClose={onClose} />
        )}
      </DialogContent>
    </Dialog>
  )
}

function Confirm({ deleted, onClose }: { deleted: string[]; onClose: () => void }) {
  const { t, i18n } = useTranslation('settings')
  const user = useMe().data!.user
  const [password, setPassword] = useState('')
  const [missing, setMissing] = useState(false)
  const remove = useMutation({
    mutationFn: async (body: { password?: string; code?: string }) => {
      await unwrap(api.POST('/api/v1/auth/me/deletion', { body }))
      // The app forgets the server, then shows the ones that are left.
      if (appServer) await servers().remove({ id: appServer.id })
      else window.location.replace(`${paths.login()}?deleted=1`)
    },
  })
  const lead = (
    <span className="grid gap-3">
      <span>
        <b className="font-semibold text-fg">{t('youSecurity.delete.goes')}</b>{' '}
        {t('youSecurity.delete.goesBody')}{' '}
        {deleted.length
          ? t('youSecurity.delete.workspaces', {
              count: deleted.length,
              names: joinNames(deleted, i18n.language),
            })
          : null}
      </span>
      <span>
        <b className="font-semibold text-fg">{t('youSecurity.delete.stays')}</b>{' '}
        {t('youSecurity.delete.staysBody')}
      </span>
      <span>{t('youSecurity.delete.forGood')}</span>
    </span>
  )
  const label = t('youSecurity.delete.submit')

  if (isApiError(remove.error) && remove.error.code === 'auth.recent_sign_in_required')
    return <SignInAgain onClose={onClose} />

  if (user.has_password && user.two_step_enabled)
    return (
      <PasswordAndCode
        lead={lead}
        submitLabel={label}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onSubmit={(values) => remove.mutate(values)}
        onCancel={onClose}
      />
    )

  if (user.two_step_enabled)
    return (
      <DialogBody className="space-y-4">
        <DialogDescription>{lead}</DialogDescription>
        <CodeEntry
          allowRecovery
          destructive
          autoFocus={false}
          submitLabel={label}
          pending={remove.isPending}
          error={remove.error}
          onSubmit={(code) => remove.mutate({ code })}
          secondary={<Button onClick={onClose}>{t('youSecurity.delete.cancel')}</Button>}
        />
      </DialogBody>
    )

  function submit(event: FormEvent) {
    event.preventDefault()
    if (user.has_password && !password) {
      setMissing(true)
      return
    }
    remove.mutate(user.has_password ? { password } : {})
  }

  return (
    <DialogBody className="space-y-4">
      <DialogDescription>{lead}</DialogDescription>
      <form onSubmit={submit} noValidate className="grid gap-4">
        {remove.error ? <FormAlert>{errorMessage(remove.error)}</FormAlert> : null}
        {user.has_password ? (
          <FormField
            label={t('youSecurity.delete.password')}
            error={missing && !password ? t('youSecurity.delete.passwordMissing') : undefined}
          >
            <PasswordInput
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </FormField>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="destructive" loading={remove.isPending}>
            {label}
          </Button>
          <Button onClick={onClose}>{t('youSecurity.delete.cancel')}</Button>
        </div>
      </form>
    </DialogBody>
  )
}

/** For who signs in through the company and has no password: a sign-in just made says it is them. */
function SignInAgain({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('settings')
  const status = useQuery({
    queryKey: ['auth-status'],
    queryFn: () => unwrap(api.GET('/api/v1/auth/status')),
  })
  const again = useMutation({
    mutationFn: async () => {
      // The browser of the phone may still be signed in from long ago, which proves nothing.
      await unwrap(api.DELETE('/api/v1/auth/sessions'))
      await servers().signIn({ url: appServer!.url })
      window.location.replace(BACK)
    },
  })
  return (
    <DialogBody className="space-y-4">
      <DialogDescription>
        {t(`youSecurity.delete.${appServer ? 'againApp' : 'again'}`)}
      </DialogDescription>
      {again.error || status.error ? (
        <FormAlert>{errorMessage(again.error ?? status.error)}</FormAlert>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {appServer ? (
          <Button variant="primary" loading={again.isPending} onClick={() => again.mutate()}>
            {t('youSecurity.delete.signIn')}
          </Button>
        ) : (
          status.data?.identity_providers.map((provider) => (
            <Button key={provider.id} asChild variant="primary">
              <a href={ssoStartUrl(provider.id, BACK)}>
                {t('youSecurity.delete.signInWith', { name: provider.name })}
              </a>
            </Button>
          ))
        )}
        <Button onClick={onClose}>{t('youSecurity.delete.cancel')}</Button>
      </div>
    </DialogBody>
  )
}
