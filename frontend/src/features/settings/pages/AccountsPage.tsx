import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { adminKeys, useInstanceUsers } from '@/features/admin/api'
import type { InstanceUser } from '@/features/admin/api'
import { ResetTwoStepDialog } from '@/features/admin/ResetTwoStepDialog'
import { formatDate, formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { Help } from '../lines/controls'
import { Advanced, LineList, Section, Thing } from '../lines/Line'
import { normalise } from '../lines/registry'
import { SettingsPage } from '../lines/SettingsPage'
import { MOST_ACCOUNTS } from './accounts/most'
import { AppLine } from './accounts/AppLine'
import { AppOfflineLine } from './accounts/AppOfflineLine'
import { DevicePushLine } from './accounts/DevicePushLine'
import { SsoDetailsLine, SsoLines, SsoWhoLine } from './accounts/SignIn'
import { Ask, LineFailed, touch } from './pieces'

const FIRST = 7

export default function AccountsPage() {
  const { t } = useTranslation('settings')
  return (
    <SettingsPage page="server.users">
      <Section title={t('serverAccounts.sections.accounts')}>
        <Accounts />
      </Section>
      <Section title={t('serverAccounts.sections.signIn')}>
        <SsoLines />
        <SsoWhoLine />
        <AppLine />
        <AppOfflineLine />
        <DevicePushLine />
      </Section>
      <Advanced>
        <SsoDetailsLine />
      </Advanced>
    </SettingsPage>
  )
}

function Accounts() {
  const { t, i18n } = useTranslation('settings')
  const me = useMe().data!.user
  const users = useInstanceUsers(MOST_ACCOUNTS)
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const [losing, setLosing] = useState<InstanceUser | null>(null)
  if (users.isError) return <LineFailed id="server.accounts" query={users} />
  const list = users.data
  const needle = normalise(query.trim())
  const matching = (list ?? []).filter((user) =>
    normalise(`${user.name} ${user.email}`).includes(needle),
  )
  const shown = needle || all ? matching : matching.slice(0, FIRST)
  const blocked = list?.filter((user) => !user.is_active).length ?? 0
  const count = formatNumber(list?.length ?? 0, i18n.language)
  return (
    <>
      <LineList
        id="server.accounts"
        value={
          list &&
          (blocked ? t('serverAccounts.accounts.value', { total: count, count: blocked }) : count)
        }
      >
        <SearchField
          value={query}
          onValueChange={setQuery}
          label={t('serverAccounts.accounts.search')}
          placeholder={t('serverAccounts.accounts.search')}
          className="mt-1.5 mb-2.5 phone:[&_input]:h-11"
        />
        {!list ? (
          <Skeleton className="h-40" />
        ) : !matching.length ? (
          <p className="border-y border-border py-3 text-fg-muted">
            {t('serverAccounts.accounts.noMatch')}
          </p>
        ) : (
          shown.map((user) => (
            <Account
              key={user.id}
              user={user}
              self={user.id === me.id}
              onLostPhone={() => setLosing(user)}
            />
          ))
        )}
        {matching.length > shown.length ? (
          <button
            type="button"
            onClick={() => setAll(true)}
            className="mt-2 min-h-9 cursor-pointer rounded-xs text-sm font-semibold text-fg-muted hover:text-fg phone:min-h-11"
          >
            {t('serverAccounts.accounts.more', { count: matching.length - shown.length })}
          </button>
        ) : null}
      </LineList>
      <ResetTwoStepDialog user={losing} onClose={() => setLosing(null)} />
    </>
  )
}

type Change = 'block' | 'unblock' | 'grant' | 'revoke'

const BODIES: Record<Change, Schemas['InstanceUserUpdate']> = {
  block: { is_active: false },
  unblock: { is_active: true },
  grant: { is_instance_admin: true },
  revoke: { is_instance_admin: false },
}

/** One account: who it is, whether it can sign in, whether it runs the server. */
function Account({
  user,
  self,
  onLostPhone,
}: {
  user: InstanceUser
  self: boolean
  onLostPhone: () => void
}) {
  const { t, i18n } = useTranslation('settings')
  const queryClient = useQueryClient()
  const notify = useToast()
  const confirmed = useConfirmed()
  const [asking, setAsking] = useState<Exclude<Change, 'unblock'> | null>(null)
  const { name } = user
  const update = useMutation({
    // Giving somebody the server, or unblocking who runs it, may ask for a fresh code.
    mutationFn: (change: Change) =>
      confirmed(() =>
        unwrap(
          api.PATCH('/api/v1/instance/users/{user_id}', {
            params: { path: { user_id: user.id } },
            body: BODIES[change],
          }),
        ),
      ),
    onSuccess: async (_, change) => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.allUsers })
      notify({ title: t(`serverAccounts.${change}.done`, { name }) })
      setAsking(null)
    },
  })
  const error = update.isError && !isCancelled(update.error) ? update.error : null
  const plain = user.is_active && !user.is_instance_admin
  const ask = (change: Exclude<Change, 'unblock'>) => {
    update.reset()
    setAsking(change)
  }
  return (
    <>
      <Thing
        id={`account:${user.id}`}
        name={name}
        icon={<Avatar name={name} userId={user.id} size="sm" decorative />}
        value={
          !user.is_active ? (
            <span className="font-regular text-fg-subtle">
              {t('serverAccounts.accounts.blocked')}
            </span>
          ) : user.is_instance_admin ? (
            t('serverAccounts.accounts.runs')
          ) : (
            <span className="font-regular text-fg-muted">{user.email}</span>
          )
        }
      >
        <div className="grid gap-3">
          <div className="grid gap-0.5">
            {plain ? null : <Help>{user.email}</Help>}
            <Help>
              {t('serverAccounts.accounts.since', {
                date: formatDate(user.created_at, i18n.language),
              })}{' '}
              {user.two_step_enabled ? t('serverAccounts.accounts.twoStep') : null}
            </Help>
          </div>
          {self ? (
            <>
              <Help>{t('serverAccounts.accounts.self')}</Help>
              {user.two_step_enabled ? (
                <Help>
                  {t('serverAccounts.accounts.ownCode')}{' '}
                  <Link
                    to={paths.security}
                    className="font-semibold text-secondary-text underline-offset-3 hover:underline"
                  >
                    {t('serverAccounts.accounts.openSecurity')}
                  </Link>
                </Help>
              ) : null}
            </>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                className={touch}
                loading={update.isPending && update.variables === 'unblock'}
                onClick={() => (user.is_active ? ask('block') : update.mutate('unblock'))}
              >
                {t(
                  user.is_active ? 'serverAccounts.block.button' : 'serverAccounts.unblock.button',
                )}
              </Button>
              <Button
                size="sm"
                className={touch}
                onClick={() => ask(user.is_instance_admin ? 'revoke' : 'grant')}
              >
                {t(`serverAccounts.${user.is_instance_admin ? 'revoke' : 'grant'}.button`)}
              </Button>
              {user.two_step_enabled ? (
                <Button size="sm" className={touch} onClick={onLostPhone}>
                  {t('serverAccounts.lostPhone.button')}
                </Button>
              ) : null}
            </div>
          )}
          {error && !asking ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
        </div>
      </Thing>
      <Ask
        open={asking !== null}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t(`serverAccounts.${asking ?? 'block'}.title`, { name })}
        confirmLabel={t(`serverAccounts.${asking ?? 'block'}.confirm`)}
        destructive={asking !== 'grant'}
        pending={update.isPending}
        error={error}
        onConfirm={() => asking && update.mutate(asking)}
      >
        <p>{t(`serverAccounts.${asking ?? 'block'}.body`, { name })}</p>
      </Ask>
    </>
  )
}
