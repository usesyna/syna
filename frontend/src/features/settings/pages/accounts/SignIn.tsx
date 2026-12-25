import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { adminKeys, useIdentityProviders } from '@/features/admin/api'
import type { IdentityProvider } from '@/features/admin/api'
import { ProviderDialog } from '@/features/admin/ProviderDialog'
import { firstInvalidDomain, parseDomains } from '@/features/admin/providers'
import { ssoStartUrl } from '@/features/auth/sso'
import { usePageState } from '../../lines/context'
import { Choices, Help, SaveField } from '../../lines/controls'
import { Line, SwitchLine, Thing } from '../../lines/Line'
import { joinNames, useLineName } from '../../lines/names'
import { useConfirmedSave } from '../confirmed'
import { Ask, LineFailed, touch, useAccessTo } from '../pieces'

/** Changes a provider and refreshes the sign-in page too. */
function useChangeProvider() {
  const queryClient = useQueryClient()
  return async (id: string, body: Schemas['IdentityProviderUpdate']) => {
    await unwrap(
      api.PATCH('/api/v1/instance/identity-providers/{provider_id}', {
        params: { path: { provider_id: id } },
        body,
      }),
    )
    await queryClient.invalidateQueries({ queryKey: adminKeys.providers })
    void queryClient.invalidateQueries({ queryKey: ['auth', 'status'] })
  }
}

/** Whether people sign in with the company account: one switch, or one for each provider. */
export function SsoLines() {
  const { t } = useTranslation('settings')
  const providers = useIdentityProviders()
  const change = useChangeProvider()
  const save = useConfirmedSave()
  const shown = useAccessTo('server.sso') !== 'hidden'
  const { saves } = usePageState()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<{ provider: IdentityProvider; line: string } | null>(
    null,
  )
  if (!shown) return null
  if (providers.isError) return <LineFailed id="server.sso" query={providers} />
  const list = providers.data
  const [only] = list ?? []

  function flip(provider: IdentityProvider, line: string, on: boolean) {
    if (!on) return setRemoving({ provider, line })
    void save(line, () => change(provider.id, { enabled: true }), {
      undo: () => change(provider.id, { enabled: false }),
      keepOpen: true,
    })
  }

  return (
    <>
      {!list || list.length < 2 ? (
        <SwitchLine
          id="server.sso"
          value={
            list &&
            (only?.enabled
              ? t('serverAccounts.sso.on', { provider: only.name })
              : t('serverAccounts.sso.off'))
          }
          checked={Boolean(only?.enabled)}
          disabled={!list}
          onCheckedChange={(on) => (only ? flip(only, 'server.sso', on) : setAdding(true))}
        />
      ) : (
        list.map((provider) => {
          const line = `sso:${provider.id}`
          return (
            <Thing
              key={provider.id}
              id={line}
              name={t('serverAccounts.sso.with', { provider: provider.name })}
              value={t(provider.enabled ? 'serverAccounts.sso.yes' : 'serverAccounts.sso.no')}
              end={
                <span className="grid place-items-center max-[760px]:size-11">
                  <Switch
                    checked={provider.enabled}
                    disabled={saves[line]?.status === 'saving'}
                    aria-label={t('serverAccounts.sso.with', { provider: provider.name })}
                    onCheckedChange={(on) => flip(provider, line, on)}
                  />
                </span>
              }
            />
          )
        })
      )}
      <ProviderDialog provider={null} open={adding} onOpenChange={setAdding} />
      <Ask
        open={removing !== null}
        onOpenChange={(open) => (open ? null : setRemoving(null))}
        title={t('serverAccounts.sso.offTitle', { provider: removing?.provider.name })}
        confirmLabel={t('serverAccounts.sso.offConfirm')}
        destructive
        onConfirm={() => {
          const { provider, line } = removing!
          setRemoving(null)
          void save(line, () => change(provider.id, { enabled: false }), { keepOpen: true })
        }}
      >
        <p>{t('serverAccounts.sso.offBody')}</p>
      </Ask>
    </>
  )
}

function useWho() {
  const { t, i18n } = useTranslation('settings')
  return (domains: string[]) =>
    domains.length
      ? t('serverAccounts.ssoWho.domains', {
          domains: joinNames(
            domains.map((domain) => `@${domain}`),
            i18n.language,
          ),
        })
      : t('serverAccounts.ssoWho.invited')
}

export function SsoWhoLine() {
  const { t } = useTranslation('settings')
  const providers = useIdentityProviders()
  const who = useWho()
  if (providers.isError) return <LineFailed id="server.ssoWho" query={providers} />
  const list = providers.data
  const enabled = list?.filter((provider) => provider.enabled) ?? []
  const said = enabled.length ? enabled : (list ?? [])
  const value =
    said.length > 1
      ? said.map((provider) => `${provider.name}: ${who(provider.allowed_domains)}`).join('. ')
      : who(said[0]?.allowed_domains ?? [])
  return (
    <Line
      id="server.ssoWho"
      fixed={!enabled.length}
      value={list && value}
      why={list && !enabled.length ? t('serverAccounts.ssoWho.noEffect') : undefined}
    >
      <div className="grid gap-5">
        {enabled.map((provider) => (
          <div key={provider.id} className="grid gap-1.5">
            {enabled.length > 1 ? <h3 className="text-sm font-semibold">{provider.name}</h3> : null}
            <ProviderWho provider={provider} several={enabled.length > 1} />
          </div>
        ))}
      </div>
    </Line>
  )
}

function ProviderWho({ provider, several }: { provider: IdentityProvider; several: boolean }) {
  const { t } = useTranslation('settings')
  const { t: tAdmin } = useTranslation('admin')
  const label = useLineName()('server.ssoWho')
  const save = useConfirmedSave()
  const { saves } = usePageState()
  const change = useChangeProvider()
  const now = provider.allowed_domains
  const [open, setOpen] = useState(now.length > 0)
  const saving = saves['server.ssoWho']?.status === 'saving'
  const store = (domains: string[]) =>
    void save('server.ssoWho', () => change(provider.id, { allowed_domains: domains }), {
      undo: () => change(provider.id, { allowed_domains: now }),
      keepOpen: several,
    })
  return (
    <div className="grid gap-2.5">
      <Choices<'invited' | 'domains'>
        label={several ? `${label}, ${provider.name}` : label}
        value={open ? 'domains' : 'invited'}
        disabled={saving}
        onChoose={(next) => {
          setOpen(next === 'domains')
          // The domains are written first: only then there is something to save.
          if (next === 'invited' && now.length) store([])
        }}
        options={[
          { value: 'invited', label: t('serverAccounts.ssoWho.invited') },
          {
            value: 'domains',
            label: t('serverAccounts.ssoWho.anyDomain'),
            hint: t('serverAccounts.ssoWho.domainsHint'),
          },
        ]}
      />
      {open ? (
        <SaveField
          key={now.join()}
          className="pl-7"
          label={tAdmin('providers.form.domains')}
          value={now.join(', ')}
          placeholder="example.com, example.org"
          autoCapitalize="none"
          autoComplete="off"
          spellCheck={false}
          help={tAdmin('providers.form.domainsHelp')}
          validate={(text) => {
            const domains = parseDomains(text)
            if (!domains.length) return t('serverAccounts.ssoWho.required')
            const wrong = firstInvalidDomain(domains)
            return wrong ? tAdmin('providers.form.domainInvalid', { domain: wrong }) : null
          }}
          saving={saving}
          onSave={(text) => store(parseDomains(text))}
        />
      ) : null}
    </div>
  )
}

export function SsoDetailsLine() {
  const { t, i18n } = useTranslation('settings')
  const providers = useIdentityProviders()
  const [editing, setEditing] = useState<IdentityProvider | 'new' | null>(null)
  if (providers.isError) return <LineFailed id="server.ssoDetails" query={providers} />
  const list = providers.data
  return (
    <>
      <Line
        id="server.ssoDetails"
        value={
          list &&
          (list.length
            ? t('serverAccounts.ssoDetails.value', {
                count: list.length,
                provider: joinNames(
                  list.map((provider) => provider.name),
                  i18n.language,
                ),
              })
            : t('serverAccounts.ssoDetails.none'))
        }
      >
        <div className="grid gap-6">
          {list?.map((provider) => (
            <Details key={provider.id} provider={provider} onEdit={() => setEditing(provider)} />
          ))}
          {list?.length ? null : <Help>{t('serverAccounts.ssoDetails.help')}</Help>}
          <Button
            size="sm"
            className={`justify-self-start ${touch}`}
            onClick={() => setEditing('new')}
          >
            {t(
              list?.length
                ? 'serverAccounts.ssoDetails.another'
                : 'serverAccounts.provider.addTitle',
            )}
          </Button>
        </div>
      </Line>
      <ProviderDialog
        provider={editing === 'new' ? null : editing}
        open={editing !== null}
        onOpenChange={(open) => (open ? null : setEditing(null))}
      />
    </>
  )
}

function Details({ provider, onEdit }: { provider: IdentityProvider; onEdit: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tAdmin } = useTranslation('admin')
  const facts: [string, string, boolean][] = [
    [t('serverAccounts.ssoDetails.provider'), provider.name, false],
    [t('serverAccounts.ssoDetails.issuer'), provider.issuer, true],
    [t('serverAccounts.ssoDetails.clientId'), provider.client_id, true],
    [t('serverAccounts.ssoDetails.secret'), t('serverAccounts.ssoDetails.secretSaved'), false],
    [t('serverAccounts.ssoDetails.scopes'), provider.scopes.join(' '), true],
    [t('serverAccounts.ssoDetails.redirect'), provider.redirect_uri, true],
  ]
  return (
    <div className="grid gap-3">
      <dl className="grid gap-x-5 gap-y-1.5 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
        {facts.map(([name, value, code]) => (
          <div key={name} className="grid sm:contents">
            <dt className="text-fg-subtle">{name}</dt>
            <dd className={code ? 'font-mono text-[0.92em] break-all' : undefined}>{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap gap-2">
        {provider.enabled ? (
          <Button asChild size="sm" className={touch}>
            <a
              href={ssoStartUrl(provider.id, null)}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={tAdmin('providers.testLabel', { name: provider.name })}
            >
              {t('serverAccounts.ssoDetails.test')}
            </a>
          </Button>
        ) : null}
        <Button size="sm" className={touch} onClick={onEdit}>
          {t('serverAccounts.ssoDetails.edit')}
        </Button>
      </div>
    </div>
  )
}
