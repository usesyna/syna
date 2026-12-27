import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { CopyField } from '@/components/CopyField'
import { ConfirmDialog } from '@/components/ConfirmDialog'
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
import { Input } from '@/components/ui/Input'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { useToast } from '@/lib/toast'
import { serverOrigin } from '@/lib/server'
import { adminKeys } from './api'
import type { IdentityProvider } from './api'
import {
  DEFAULT_SCOPES,
  defaultRedirectUri,
  hasRequiredScopes,
  isIssuer,
  parseScopes,
} from './providers'

interface ProviderDialogProps {
  /** The provider to change, or null to add one. */
  provider: IdentityProvider | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * The technical side of signing in with the company account. Whether it is on and who gets in
 * that way are lines of the page; a new one starts on, for the people who have an invite.
 */
export function ProviderDialog({ provider, open, onOpenChange }: ProviderDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col">
        {open ? <ProviderForm provider={provider} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function ProviderForm({
  provider,
  onDone,
}: {
  provider: IdentityProvider | null
  onDone: () => void
}) {
  const { t } = useTranslation('admin')
  const { t: tSettings } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const editing = provider !== null
  const confirmed = useConfirmed()
  const [name, setName] = useState(provider?.name ?? '')
  const [issuer, setIssuer] = useState(provider?.issuer ?? '')
  const [clientId, setClientId] = useState(provider?.client_id ?? '')
  const [secret, setSecret] = useState('')
  const [replacingSecret, setReplacingSecret] = useState(!editing)
  const [scopes, setScopes] = useState((provider?.scopes ?? DEFAULT_SCOPES).join(' '))
  const [removing, setRemoving] = useState(false)
  const [showErrors, setShowErrors] = useState(false)

  const parsedScopes = parseScopes(scopes)

  const errors = {
    name: !name.trim() ? t('providers.form.nameRequired') : undefined,
    issuer: !issuer.trim()
      ? t('providers.form.issuerRequired')
      : !isIssuer(issuer)
        ? t('providers.form.issuerInvalid')
        : undefined,
    clientId: !clientId.trim() ? t('providers.form.clientIdRequired') : undefined,
    secret: replacingSecret && !secret ? t('providers.form.secretRequired') : undefined,
    scopes: !hasRequiredScopes(parsedScopes) ? t('providers.form.scopesInvalid') : undefined,
  }
  const valid = Object.values(errors).every((error) => !error)

  function send() {
    const body = {
      name: name.trim(),
      issuer: issuer.trim(),
      client_id: clientId.trim(),
      scopes: parsedScopes,
    }
    if (!provider) {
      const created: Schemas['IdentityProviderCreate'] = {
        ...body,
        client_secret: secret,
        allowed_domains: [],
        enabled: true,
      }
      return unwrap(api.POST('/api/v1/instance/identity-providers', { body: created }))
    }
    return unwrap(
      api.PATCH('/api/v1/instance/identity-providers/{provider_id}', {
        params: { path: { provider_id: provider.id } },
        // The stored secret is never sent back: it changes only when a new one is typed.
        body: { ...body, client_secret: replacingSecret ? secret : undefined },
      }),
    )
  }

  async function done(title: string) {
    await queryClient.invalidateQueries({ queryKey: adminKeys.providers })
    void queryClient.invalidateQueries({ queryKey: ['auth', 'status'] })
    notify({ title })
    onDone()
  }

  const save = useMutation({
    // A provider can sign people in, so saving one may ask for a fresh code and then goes on.
    mutationFn: () => confirmed(send),
    onSuccess: () => done(tSettings('serverAccounts.provider.saved')),
  })
  const remove = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/instance/identity-providers/{provider_id}', {
          params: { path: { provider_id: id } },
        }),
      ),
    onSuccess: () => done(t('providers.removed', { name: provider?.name ?? '' })),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (valid) save.mutate()
  }

  const shown = <K extends keyof typeof errors>(key: K) => (showErrors ? errors[key] : undefined)

  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-col">
      <DialogHeader
        title={editing ? provider.name : tSettings('serverAccounts.provider.addTitle')}
      />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription className="sr-only">{t('providers.lead')}</DialogDescription>
        {editing ? null : <Guide />}
        {save.isError && !isCancelled(save.error) ? (
          <FormAlert>{errorMessage(save.error)}</FormAlert>
        ) : null}
        <FormField
          label={tSettings('serverAccounts.provider.name')}
          help={t('providers.form.nameHelp')}
          error={shown('name')}
        >
          <Input
            autoFocus
            value={name}
            maxLength={120}
            placeholder={tSettings('serverAccounts.provider.namePlaceholder')}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <FormField
          label={tSettings('serverAccounts.ssoDetails.issuer')}
          help={t('providers.form.issuerHelp')}
          error={shown('issuer')}
        >
          <Input
            type="url"
            inputMode="url"
            spellCheck={false}
            value={issuer}
            placeholder="https://login.example.com"
            onChange={(event) => setIssuer(event.target.value)}
          />
        </FormField>
        <FormField label={t('providers.form.clientId')} error={shown('clientId')}>
          <Input
            spellCheck={false}
            autoComplete="off"
            value={clientId}
            onChange={(event) => setClientId(event.target.value)}
          />
        </FormField>
        {replacingSecret ? (
          <FormField
            label={t('providers.form.secret')}
            help={editing ? t('providers.form.secretReplaceHelp') : t('providers.form.secretHelp')}
            error={shown('secret')}
          >
            <PasswordInput
              autoComplete="off"
              value={secret}
              onChange={(event) => setSecret(event.target.value)}
            />
          </FormField>
        ) : (
          <div className="grid gap-1.5">
            <span className="text-sm font-semibold">{t('providers.form.secret')}</span>
            <div className="flex items-center gap-3">
              <span className="inline-flex h-(--control-md) flex-1 items-center rounded-sm border border-border bg-subtle px-2.5 text-fg-muted">
                {t('providers.form.secretSet')}
              </span>
              <Button
                onClick={() => {
                  setSecret('')
                  setReplacingSecret(true)
                }}
              >
                {t('providers.form.secretChange')}
              </Button>
            </div>
            <p className="text-xs leading-snug text-fg-subtle">{t('providers.form.secretKept')}</p>
          </div>
        )}
        <details open={showErrors && Boolean(errors.scopes)} className="group -mt-1">
          <summary className="cursor-pointer text-sm font-semibold text-fg-muted hover:text-fg">
            {t('providers.form.advanced')}
          </summary>
          <FormField
            className="mt-3"
            label={t('providers.form.scopes')}
            help={t('providers.form.scopesHelp')}
            error={shown('scopes')}
          >
            <Input
              spellCheck={false}
              value={scopes}
              onChange={(event) => setScopes(event.target.value)}
            />
          </FormField>
        </details>
      </DialogBody>
      <DialogFooter>
        {provider ? (
          <Button
            variant="ghost"
            className="mr-auto text-danger-text max-[760px]:h-11"
            onClick={() => setRemoving(true)}
          >
            {tSettings('serverAccounts.provider.remove')}
          </Button>
        ) : null}
        <DialogClose asChild>
          <Button variant="ghost" className="max-[760px]:h-11">
            {tSettings('page.cancel')}
          </Button>
        </DialogClose>
        <Button
          type="submit"
          variant="primary"
          className="max-[760px]:h-11"
          loading={save.isPending}
        >
          {tSettings('page.save')}
        </Button>
      </DialogFooter>
      {provider ? (
        <ConfirmDialog
          open={removing}
          onOpenChange={setRemoving}
          title={tSettings('serverAccounts.provider.removeTitle', { name: provider.name })}
          confirmLabel={tSettings('serverAccounts.provider.removeConfirm')}
          cancelLabel={tSettings('page.keep')}
          destructive
          pending={remove.isPending}
          error={remove.error}
          onConfirm={() => remove.mutate(provider.id)}
        >
          <p>{t('providers.removeBody', { name: provider.name })}</p>
          <p>{tSettings('serverAccounts.provider.removeKeep')}</p>
        </ConfirmDialog>
      ) : null}
    </form>
  )
}

/** What to do at the company's provider first, with the address it needs to be told. */
function Guide() {
  const { t } = useTranslation('settings')
  const { t: tAdmin } = useTranslation('admin')
  return (
    <details className="text-sm">
      <summary className="cursor-pointer font-semibold text-secondary-text">
        {t('serverAccounts.provider.guide')}
      </summary>
      <div className="mt-3 grid gap-4">
        <ol className="grid list-decimal gap-2 pl-5 text-fg-muted marker:text-fg-subtle">
          <li>{tAdmin('providers.guide.create')}</li>
          <li>{tAdmin('providers.guide.redirect')}</li>
          <li>{t('serverAccounts.provider.guideCopy')}</li>
          <li>{t('serverAccounts.provider.guideWho')}</li>
          <li>{t('serverAccounts.provider.guideTest')}</li>
        </ol>
        <div className="grid gap-1.5">
          <CopyField
            value={defaultRedirectUri(serverOrigin)}
            label={t('serverAccounts.ssoDetails.redirect')}
          />
          <p className="text-xs text-fg-subtle">{tAdmin('providers.guide.redirectHelp')}</p>
        </div>
      </div>
    </details>
  )
}
