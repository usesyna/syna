import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { AddPasskeyDialog, RemovePasskeyDialog } from '@/features/account/PasskeyDialogs'
import { passkeyErrorMessage, passkeyKeys, usePasskeys } from '@/features/account/passkeys'
import type { Passkey } from '@/features/account/passkeys'
import { formatDate, formatRelative } from '@/lib/format'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { passkeysSupported } from '@/lib/webauthn'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Item, Items, LineFailed, touch } from '../pieces'

/** Signing in with a fingerprint, a face or the PIN of a device. */
export function PasskeysLine() {
  const { t, i18n } = useTranslation('settings')
  const { t: tAccount } = useTranslation('account')
  const user = useMe().data!.user
  const phone = useMediaQuery(PHONE)
  const passkeys = usePasskeys()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Passkey | null>(null)
  if (passkeys.isError) return <LineFailed id="you.passkeys" query={passkeys} />
  const list = passkeys.data
  return (
    <>
      <Line
        id="you.passkeys"
        value={
          !list
            ? undefined
            : list.length
              ? t('youSecurity.passkeys.value', {
                  names: joinNames(
                    list.map((passkey) => passkey.name),
                    i18n.language,
                  ),
                })
              : t('youSecurity.passkeys.none')
        }
      >
        {list ? (
          <div className="grid gap-3">
            {list.length ? (
              <Items>
                {list.map((passkey) => (
                  <PasskeyItem
                    key={passkey.id}
                    passkey={passkey}
                    onRemove={() => setRemoving(passkey)}
                  />
                ))}
              </Items>
            ) : null}
            {!user.has_password ? (
              <Help>{tAccount('passkeys.needsPassword')}</Help>
            ) : !passkeysSupported() ? (
              <Help>{tAccount('passkeys.unsupported')}</Help>
            ) : (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                <Button className={touch} onClick={() => setAdding(true)}>
                  <Plus aria-hidden />
                  {t(`youSecurity.passkeys.${phone ? 'addPhone' : 'addComputer'}`)}
                </Button>
                <Help>{t('youSecurity.passkeys.addHelp')}</Help>
              </div>
            )}
          </div>
        ) : null}
      </Line>
      {adding ? (
        <AddPasskeyDialog withCode={user.two_step_enabled} onClose={() => setAdding(false)} />
      ) : null}
      {removing ? (
        <RemovePasskeyDialog
          passkey={removing}
          withCode={user.two_step_enabled}
          onClose={() => setRemoving(null)}
        />
      ) : null}
    </>
  )
}

function PasskeyItem({ passkey, onRemove }: { passkey: Passkey; onRemove: () => void }) {
  const { t, i18n } = useTranslation('settings')
  const [renaming, setRenaming] = useState(false)
  const [now] = useState(() => Date.now())
  if (renaming)
    return (
      <li className="py-2">
        <RenameForm passkey={passkey} onClose={() => setRenaming(false)} />
      </li>
    )
  const facts = [
    now - new Date(passkey.created_at).getTime() < 60_000
      ? t('youSecurity.passkeys.addedNow')
      : t('youSecurity.passkeys.added', { date: formatDate(passkey.created_at, i18n.language) }),
    passkey.last_used_at
      ? t('youSecurity.passkeys.lastUsed', {
          when: formatRelative(passkey.last_used_at, i18n.language),
        })
      : t('youSecurity.passkeys.neverUsed'),
    passkey.synced ? t('youSecurity.passkeys.synced') : null,
  ]
  return (
    <Item
      title={passkey.name}
      sub={facts.filter(Boolean).join(', ')}
      end={
        <>
          <Button
            size="sm"
            variant="ghost"
            className={touch}
            aria-label={`${t('youSecurity.passkeys.rename')} ${passkey.name}`}
            onClick={() => setRenaming(true)}
          >
            {t('youSecurity.passkeys.rename')}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={touch}
            aria-label={t('youSecurity.passkeys.removeNamed', { name: passkey.name })}
            onClick={onRemove}
          >
            {t('youSecurity.passkeys.remove')}
          </Button>
        </>
      }
    />
  )
}

function RenameForm({ passkey, onClose }: { passkey: Passkey; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tAccount } = useTranslation('account')
  const queryClient = useQueryClient()
  const [name, setName] = useState(passkey.name)
  const rename = useMutation({
    mutationFn: (next: string) =>
      unwrap(
        api.PATCH('/api/v1/auth/passkeys/{passkey_id}', {
          params: { path: { passkey_id: passkey.id } },
          body: { name: next },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: passkeyKeys.list })
      onClose()
    },
  })
  function submit(event: FormEvent) {
    event.preventDefault()
    const next = name.trim()
    if (!next) return
    if (next === passkey.name) onClose()
    else rename.mutate(next)
  }
  return (
    <form
      onSubmit={submit}
      noValidate
      // Escape leaves the name as it was, not the line.
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        onClose()
      }}
    >
      <FormField
        label={<span className="sr-only">{tAccount('passkeys.name')}</span>}
        error={
          !name.trim()
            ? tAccount('passkeys.nameRequired')
            : rename.isError
              ? passkeyErrorMessage(rename.error, tAccount)
              : undefined
        }
      >
        <span className="flex flex-wrap items-center gap-2">
          <Input
            autoFocus
            maxLength={120}
            className="min-w-40 flex-1 max-[760px]:h-11"
            value={name}
            onFocus={(event) => event.target.select()}
            onChange={(event) => setName(event.target.value)}
          />
          <Button type="submit" variant="primary" className={touch} loading={rename.isPending}>
            {t('page.save')}
          </Button>
          <Button variant="ghost" className={touch} onClick={onClose}>
            {t('page.cancel')}
          </Button>
        </span>
      </FormField>
    </form>
  )
}
