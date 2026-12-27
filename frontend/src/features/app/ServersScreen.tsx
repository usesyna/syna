import { useMutation, useQuery } from '@tanstack/react-query'
import { ChevronRight, LogOut, MoreHorizontal, Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { phone, servers } from '@/lib/server'
import type { AppServer } from '@/lib/server'
import { serverAddress, serverName } from './model'
import { useAppSignIn } from './useAppSignIn'

/** The first screen of the app: the servers of this device, and the way to add one. */
export function ServersScreen() {
  const { t } = useTranslation('app')
  const list = useQuery({ queryKey: ['app', 'servers'], queryFn: () => servers().list() })
  const link = useQuery({ queryKey: ['app', 'link'], queryFn: () => phone().link(), staleTime: 0 })
  const { refetch } = link
  useEffect(() => {
    const listening = phone().addListener('link', () => void refetch())
    return () => listening.remove()
  }, [refetch])
  const [adding, setAdding] = useState(false)
  if (!list.data || link.isPending) return <AuthLoading />
  // A link of a server that is not here: its address is written, and the person decides.
  const asked = link.data?.unknown
  const known = list.data.servers
  const first = known.length === 0
  return (
    <AuthLayout
      title={t(first ? 'servers.first' : 'servers.title')}
      documentTitle={t('servers.documentTitle')}
      lead={t(first ? 'servers.firstLead' : 'servers.lead')}
    >
      <div className="grid gap-5">
        {first ? null : (
          <ul
            aria-label={t('servers.list')}
            className="divide-y divide-border border-y border-border"
          >
            {known.map((server) => (
              <ServerRow key={server.id} server={server} onRemoved={() => void list.refetch()} />
            ))}
          </ul>
        )}
        {first || adding || asked ? (
          <AddServer
            key={asked}
            asked={asked}
            onCancel={
              first
                ? undefined
                : () => {
                    setAdding(false)
                    if (asked)
                      void phone()
                        .forgetLink()
                        .then(() => refetch())
                  }
            }
          />
        ) : (
          <Button size="lg" onClick={() => setAdding(true)}>
            <Plus aria-hidden />
            {t('servers.add')}
          </Button>
        )}
      </div>
    </AuthLayout>
  )
}

function ServerRow({ server, onRemoved }: { server: AppServer; onRemoved: () => void }) {
  const { t } = useTranslation('app')
  const [removing, setRemoving] = useState(false)
  const name = serverName(server.url)
  const remove = useMutation({
    mutationFn: () => servers().remove({ id: server.id }),
    onSuccess: onRemoved,
  })
  return (
    <li className="flex items-center gap-1">
      <button
        type="button"
        onClick={() => void servers().activate({ id: server.id })}
        className="flex min-h-15 min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-sm py-2 text-left outline-none focus-visible:shadow-focus"
      >
        <span className="min-w-0 flex-1">
          <b className="block truncate font-semibold">{name}</b>
          <span className="block truncate text-sm text-fg-muted">{server.person}</span>
        </span>
        <ChevronRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton
            label={t('servers.options', { server: name })}
            tooltip={false}
            icon={<MoreHorizontal aria-hidden />}
            className="size-11"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem icon={<LogOut aria-hidden />} onSelect={() => setRemoving(true)}>
            {t('servers.remove')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={removing}
        onOpenChange={setRemoving}
        title={t('servers.removeTitle', { server: name })}
        confirmLabel={t('servers.removeConfirm')}
        destructive
        pending={remove.isPending}
        onConfirm={() => remove.mutate()}
      >
        {t('servers.removeBody')}
      </ConfirmDialog>
    </li>
  )
}

function AddServer({ asked, onCancel }: { asked?: string; onCancel?: () => void }) {
  const { t } = useTranslation('app')
  const signIn = useAppSignIn()
  const [typed, setTyped] = useState(asked ?? '')
  const [wrong, setWrong] = useState(false)
  return (
    <form
      noValidate
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        const address = serverAddress(typed)
        setWrong(!address)
        if (address) signIn.mutate(address)
      }}
    >
      <FormField
        label={t('servers.address')}
        help={t('servers.help')}
        error={wrong ? t('errors.address') : undefined}
      >
        <Input
          type="url"
          inputMode="url"
          autoComplete="url"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          placeholder={t('servers.placeholder')}
          value={typed}
          className="h-11"
          onChange={(event) => {
            setTyped(event.target.value)
            setWrong(false)
            signIn.reset()
          }}
        />
      </FormField>
      {asked && typed === asked ? <p className="text-sm text-fg-muted">{t('link.check')}</p> : null}
      {signIn.failure ? <FormAlert>{signIn.failure}</FormAlert> : null}
      <div className="grid gap-2">
        <Button type="submit" variant="primary" size="lg" loading={signIn.isPending}>
          {t('servers.continue')}
        </Button>
        {onCancel ? (
          <Button size="lg" onClick={onCancel}>
            {t('servers.cancel')}
          </Button>
        ) : null}
      </div>
    </form>
  )
}
