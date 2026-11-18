import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Fingerprint } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { useMe } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Input } from '@/components/ui/Input'
import { formatDate, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { passkeysSupported } from '@/lib/webauthn'
import { AddPasskeyDialog, RemovePasskeyDialog } from './PasskeyDialogs'
import { passkeyErrorMessage, passkeyKeys, usePasskeys } from './passkeys'
import type { Passkey } from './passkeys'

/**
 * The passkeys of the account: what they are, the list, adding, renaming and removing. An
 * account without a password is told why it has none; a browser without passkeys still lists
 * and removes them.
 */
export function PasskeysSection() {
  const { t } = useTranslation('account')
  const me = useMe().data
  const passkeys = usePasskeys()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Passkey | null>(null)

  if (!me) return null
  if (!me.user.has_password) return <Callout tone="note">{t('passkeys.needsPassword')}</Callout>
  if (passkeys.isPending) return <ListLoading rows={2} />
  if (passkeys.isError) {
    return <LoadError error={passkeys.error} onRetry={passkeys.refetch} className="p-0 sm:p-0" />
  }

  const supported = passkeysSupported()
  const withCode = me.user.two_step_enabled

  return (
    <div className="grid gap-4">
      <p className="text-fg-muted">{t('passkeys.about')}</p>
      {passkeys.data.length > 0 ? (
        <ul className="border-y border-border">
          {passkeys.data.map((passkey) => (
            <PasskeyRow key={passkey.id} passkey={passkey} onRemove={() => setRemoving(passkey)} />
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-subtle">{t('passkeys.empty')}</p>
      )}
      {!supported ? (
        <Callout tone="note">{t('passkeys.unsupported')}</Callout>
      ) : (
        <div>
          <Button variant="primary" onClick={() => setAdding(true)}>
            {t('passkeys.add')}
          </Button>
        </div>
      )}
      {adding ? <AddPasskeyDialog withCode={withCode} onClose={() => setAdding(false)} /> : null}
      {removing ? (
        <RemovePasskeyDialog
          passkey={removing}
          withCode={withCode}
          onClose={() => setRemoving(null)}
        />
      ) : null}
    </div>
  )
}

function PasskeyRow({ passkey, onRemove }: { passkey: Passkey; onRemove: () => void }) {
  const { t, i18n } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [name, setName] = useState<string | null>(null)
  const editing = name !== null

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
      setName(null)
      notify({ title: t('passkeys.renamed') })
    },
  })

  function cancel() {
    setName(null)
    rename.reset()
  }

  function save(event: FormEvent) {
    event.preventDefault()
    const next = (name ?? '').trim()
    if (!next) return
    if (next === passkey.name) cancel()
    else rename.mutate(next)
  }

  const empty = editing && !name.trim()
  const error = empty
    ? t('passkeys.nameRequired')
    : rename.isError
      ? passkeyErrorMessage(rename.error, t)
      : undefined

  return (
    <li className="flex flex-wrap items-center gap-3 border-b border-border py-3 last:border-b-0">
      <Fingerprint aria-hidden className="shrink-0 text-fg-subtle" />
      {editing ? (
        <form onSubmit={save} noValidate className="grid min-w-0 flex-1 gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              autoFocus
              aria-label={t('passkeys.name')}
              aria-invalid={error ? true : undefined}
              maxLength={120}
              className="min-w-40 flex-1"
              value={name}
              onFocus={(event) => event.target.select()}
              onChange={(event) => setName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') cancel()
              }}
            />
            <Button type="submit" size="sm" variant="primary" loading={rename.isPending}>
              {t('passkeys.save')}
            </Button>
            <Button size="sm" onClick={cancel}>
              {t('passkeys.cancel')}
            </Button>
          </div>
          {error ? (
            <p role="alert" className="text-xs leading-snug text-danger-text">
              {error}
            </p>
          ) : null}
        </form>
      ) : (
        <>
          <div className="grid min-w-0 flex-1 gap-0.5 text-sm">
            <p className="flex flex-wrap items-center gap-2 font-medium text-fg">
              <span className="min-w-0 break-words">{passkey.name}</span>
              {passkey.synced ? (
                <Badge title={t('passkeys.syncedHelp')}>{t('passkeys.synced')}</Badge>
              ) : null}
            </p>
            <p className="text-fg-subtle">
              {t('passkeys.added', { date: formatDate(passkey.created_at, i18n.language) })}
              {' · '}
              {passkey.last_used_at
                ? t('passkeys.lastUsed', {
                    when: formatRelative(passkey.last_used_at, i18n.language),
                  })
                : t('passkeys.neverUsed')}
            </p>
          </div>
          {/* On a narrow screen the buttons go under the name, in line with it. */}
          <div className="flex w-full shrink-0 gap-2 pl-7 sm:w-auto sm:pl-0">
            <Button
              size="sm"
              aria-label={t('passkeys.renameLabel', { name: passkey.name })}
              onClick={() => setName(passkey.name)}
            >
              {t('passkeys.rename')}
            </Button>
            <Button
              size="sm"
              aria-label={t('passkeys.removeLabel', { name: passkey.name })}
              onClick={onRemove}
            >
              {t('passkeys.remove')}
            </Button>
          </div>
        </>
      )}
    </li>
  )
}
