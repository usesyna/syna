import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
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
import { adminKeys } from './api'
import type { IdentityProvider } from './api'
import {
  DEFAULT_SCOPES,
  firstInvalidDomain,
  hasRequiredScopes,
  isIssuer,
  parseDomains,
  parseScopes,
} from './providers'

type Who = 'invited' | 'domains'

interface ProviderDialogProps {
  /** The provider to change, or null to add one. */
  provider: IdentityProvider | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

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
  const queryClient = useQueryClient()
  const notify = useToast()
  const editing = provider !== null
  const confirmed = useConfirmed()
  const [name, setName] = useState(provider?.name ?? '')
  const [issuer, setIssuer] = useState(provider?.issuer ?? '')
  const [clientId, setClientId] = useState(provider?.client_id ?? '')
  const [secret, setSecret] = useState('')
  const [replacingSecret, setReplacingSecret] = useState(!editing)
  const [who, setWho] = useState<Who>(
    provider && provider.allowed_domains.length === 0 ? 'invited' : 'domains',
  )
  const [domains, setDomains] = useState(provider?.allowed_domains.join(', ') ?? '')
  const [scopes, setScopes] = useState((provider?.scopes ?? DEFAULT_SCOPES).join(' '))
  const [enabled, setEnabled] = useState(provider?.enabled ?? true)
  const [showErrors, setShowErrors] = useState(false)

  const parsedDomains = who === 'domains' ? parseDomains(domains) : []
  const badDomain = firstInvalidDomain(parsedDomains)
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
    domains:
      who === 'domains' && parsedDomains.length === 0
        ? t('providers.form.domainsRequired')
        : badDomain
          ? t('providers.form.domainInvalid', { domain: badDomain })
          : undefined,
    scopes: !hasRequiredScopes(parsedScopes) ? t('providers.form.scopesInvalid') : undefined,
  }
  const valid = Object.values(errors).every((error) => !error)

  function send() {
    const body: Schemas['IdentityProviderCreate'] = {
      name: name.trim(),
      issuer: issuer.trim(),
      client_id: clientId.trim(),
      client_secret: secret,
      scopes: parsedScopes,
      allowed_domains: parsedDomains,
      enabled,
    }
    if (!provider) return unwrap(api.POST('/api/v1/instance/identity-providers', { body }))
    return unwrap(
      api.PATCH('/api/v1/instance/identity-providers/{provider_id}', {
        params: { path: { provider_id: provider.id } },
        // The stored secret is never sent back: it changes only when a new one is typed.
        body: { ...body, client_secret: replacingSecret ? secret : undefined },
      }),
    )
  }

  const save = useMutation({
    // A provider can sign people in, so saving one may ask for a fresh code and then goes on.
    mutationFn: () => confirmed(send),
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.providers })
      await queryClient.invalidateQueries({ queryKey: ['auth', 'status'] })
      notify({ title: t(editing ? 'providers.saved' : 'providers.added', { name: saved.name }) })
      onDone()
    },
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
        title={editing ? t('providers.form.editTitle') : t('providers.form.addTitle')}
      />
      <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
        <DialogDescription className="sr-only">{t('providers.lead')}</DialogDescription>
        {save.isError && !isCancelled(save.error) ? (
          <FormAlert>{errorMessage(save.error)}</FormAlert>
        ) : null}
        <FormField
          label={t('providers.form.name')}
          help={t('providers.form.nameHelp')}
          error={shown('name')}
        >
          <Input
            autoFocus
            value={name}
            maxLength={120}
            placeholder={t('providers.form.namePlaceholder')}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <FormField
          label={t('providers.form.issuer')}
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
        <ChoiceList<Who>
          legend={t('providers.form.who')}
          value={who}
          onValueChange={setWho}
          choices={[
            {
              value: 'invited',
              label: t('providers.form.whoInvited'),
              description: t('providers.form.whoInvitedHelp'),
            },
            {
              value: 'domains',
              label: t('providers.form.whoDomains'),
              description: t('providers.form.whoDomainsHelp'),
            },
          ]}
        />
        {who === 'domains' ? (
          <FormField
            label={t('providers.form.domains')}
            help={t('providers.form.domainsHelp')}
            error={shown('domains')}
          >
            <Input
              spellCheck={false}
              autoCapitalize="none"
              value={domains}
              placeholder="example.com, example.org"
              onChange={(event) => setDomains(event.target.value)}
            />
          </FormField>
        ) : null}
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
        <div className="grid gap-1">
          <Switch
            label={<span className="font-semibold">{t('providers.form.enabled')}</span>}
            checked={enabled}
            onCheckedChange={setEnabled}
          />
          <p className="text-xs leading-snug text-fg-subtle">{t('providers.form.enabledHelp')}</p>
        </div>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('providers.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={save.isPending}>
          {editing ? t('providers.form.save') : t('providers.form.add')}
        </Button>
      </DialogFooter>
    </form>
  )
}
