import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Ellipsis, PauseCircle, PlayCircle, ShieldMinus, ShieldOff, ShieldPlus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useMe } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { SearchField } from '@/components/ui/Input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { isCancelled, TwoStepConfirmProvider, useConfirmed } from '@/features/account/confirmation'
import { formatDate } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { AdminPage } from './AdminPage'
import { ResetTwoStepDialog } from './ResetTwoStepDialog'
import { adminKeys, useInstanceUsers } from './api'
import type { InstanceUser } from './api'

const PAGE = 100
type Change = 'deactivate' | 'reactivate' | 'grant' | 'revoke'

const BODIES: Record<Change, Schemas['InstanceUserUpdate']> = {
  deactivate: { is_active: false },
  reactivate: { is_active: true },
  grant: { is_instance_admin: true },
  revoke: { is_instance_admin: false },
}

export function UsersPage() {
  const { t } = useTranslation('admin')
  const me = useMe().data
  const [limit, setLimit] = useState(PAGE)
  const users = useInstanceUsers(limit)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [query, setQuery] = useState('')
  const [pending, setPending] = useState<{ user: InstanceUser; change: Change } | null>(null)
  const [resetting, setResetting] = useState<InstanceUser | null>(null)

  const needle = query.trim().toLowerCase()
  const shown = (users.data ?? []).filter(
    (user) => !needle || user.name.toLowerCase().includes(needle) || user.email.includes(needle),
  )
  const activeAdmins = (users.data ?? []).filter((user) => user.is_instance_admin && user.is_active)

  const actions = (user: InstanceUser) =>
    user.id === me?.user.id ? null : (
      <UserActions
        user={user}
        lastAdmin={user.is_instance_admin && user.is_active && activeAdmins.length === 1}
        onChange={(change) => setPending({ user, change })}
        onResetTwoStep={() => setResetting(user)}
      />
    )

  return (
    <AdminPage title={t('users.title')} lead={t('users.lead')}>
      <SearchField
        value={query}
        onValueChange={setQuery}
        label={t('users.search')}
        placeholder={t('users.search')}
        className="mb-4 max-w-80"
      />
      {me?.user.two_step_enabled ? (
        <p className="mb-4 text-sm text-fg-subtle">
          {t('users.ownTwoStep')}{' '}
          <Link to={paths.security} className="font-medium underline underline-offset-2">
            {t('users.ownTwoStepLink')}
          </Link>
        </p>
      ) : null}
      {users.isPending ? (
        <ListLoading rows={4} />
      ) : users.isError ? (
        <LoadError error={users.error} onRetry={users.refetch} className="p-0 sm:p-0" />
      ) : shown.length === 0 ? (
        <p className="border-y border-border py-3 text-sm text-fg-muted">{t('users.noMatch')}</p>
      ) : narrow ? (
        <StackedList>
          {shown.map((user) => (
            <StackedItem
              key={user.id}
              title={<UserName user={user} isSelf={user.id === me?.user.id} />}
              actions={actions(user)}
            >
              <StackedField label={t('users.status')}>
                <UserBadges user={user} />
              </StackedField>
              <StackedField label={t('users.joined')}>
                <Joined user={user} />
              </StackedField>
            </StackedItem>
          ))}
        </StackedList>
      ) : (
        <div className="relative overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('users.name')}</TableHead>
                <TableHead>{t('users.status')}</TableHead>
                <TableHead>{t('users.joined')}</TableHead>
                <TableHead>
                  <span className="sr-only">{t('users.actionsColumn')}</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((user) => (
                <TableRow key={user.id}>
                  <TableCell className="py-2">
                    <UserName user={user} isSelf={user.id === me?.user.id} />
                  </TableCell>
                  <TableCell>
                    <UserBadges user={user} />
                  </TableCell>
                  <TableCell variant="date">
                    <Joined user={user} />
                  </TableCell>
                  <TableCell className="w-10 text-right">{actions(user)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {users.data?.length === limit && limit < 500 ? (
        <Button className="mt-4" onClick={() => setLimit((value) => value + PAGE)}>
          {t('users.more')}
        </Button>
      ) : null}
      <TwoStepConfirmProvider>
        <ChangeDialog pending={pending} onClose={() => setPending(null)} />
      </TwoStepConfirmProvider>
      <ResetTwoStepDialog user={resetting} onClose={() => setResetting(null)} />
    </AdminPage>
  )
}

function UserName({ user, isSelf }: { user: InstanceUser; isSelf: boolean }) {
  const { t } = useTranslation('admin')
  return (
    <span className="flex items-center gap-2.5">
      <Avatar name={user.name} decorative />
      <span className="grid leading-snug">
        <span className="font-medium text-fg">
          {user.name}
          {isSelf ? (
            <span className="ml-1.5 font-regular text-fg-subtle">({t('users.you')})</span>
          ) : null}
        </span>
        <span className="text-xs text-fg-subtle">{user.email}</span>
      </span>
    </span>
  )
}

function UserBadges({ user }: { user: InstanceUser }) {
  const { t } = useTranslation('admin')
  return (
    <span className="inline-flex flex-wrap gap-1.5">
      {user.is_active ? (
        <Badge tone="success">{t('users.active')}</Badge>
      ) : (
        <Badge tone="warning">{t('users.deactivated')}</Badge>
      )}
      {user.is_instance_admin ? <Badge tone="info">{t('users.admin')}</Badge> : null}
      {user.two_step_enabled ? <Badge>{t('users.twoStep')}</Badge> : null}
    </span>
  )
}

function Joined({ user }: { user: InstanceUser }) {
  const { i18n } = useTranslation()
  return <>{formatDate(user.created_at, i18n.language)}</>
}

function UserActions({
  user,
  lastAdmin,
  onChange,
  onResetTwoStep,
}: {
  user: InstanceUser
  lastAdmin: boolean
  onChange: (change: Change) => void
  onResetTwoStep: () => void
}) {
  const { t } = useTranslation('admin')
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <IconButton
          label={t('users.actions', { name: user.name })}
          icon={<Ellipsis aria-hidden />}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {user.is_active ? (
          <DropdownMenuItem
            icon={<PauseCircle aria-hidden />}
            disabled={lastAdmin}
            onSelect={() => onChange('deactivate')}
          >
            {t('users.menu.deactivate')}
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem
            icon={<PlayCircle aria-hidden />}
            onSelect={() => onChange('reactivate')}
          >
            {t('users.menu.reactivate')}
          </DropdownMenuItem>
        )}
        {user.is_instance_admin ? (
          <DropdownMenuItem
            icon={<ShieldMinus aria-hidden />}
            disabled={lastAdmin}
            onSelect={() => onChange('revoke')}
          >
            {t('users.menu.revoke')}
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem icon={<ShieldPlus aria-hidden />} onSelect={() => onChange('grant')}>
            {t('users.menu.grant')}
          </DropdownMenuItem>
        )}
        {user.two_step_enabled ? (
          <DropdownMenuItem icon={<ShieldOff aria-hidden />} onSelect={onResetTwoStep}>
            {t('users.menu.resetTwoStep')}
          </DropdownMenuItem>
        ) : null}
        {lastAdmin ? (
          <p className="max-w-60 px-2 pt-1 pb-1.5 text-xs leading-snug text-fg-subtle">
            {t('users.lastAdmin')}
          </p>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function ChangeDialog({
  pending,
  onClose,
}: {
  pending: { user: InstanceUser; change: Change } | null
  onClose: () => void
}) {
  const { t } = useTranslation('admin')
  const queryClient = useQueryClient()
  const notify = useToast()
  // Granting administration, or reactivating an administrator, may ask for a fresh code.
  const confirmed = useConfirmed()
  const update = useMutation({
    mutationFn: ({ user, change }: { user: InstanceUser; change: Change }) =>
      confirmed(() =>
        unwrap(
          api.PATCH('/api/v1/instance/users/{user_id}', {
            params: { path: { user_id: user.id } },
            body: BODIES[change],
          }),
        ),
      ),
    onSuccess: async (_, { user, change }) => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.allUsers })
      notify({ title: t(`users.${change}.done`, { name: user.name }) })
      onClose()
    },
  })
  const change = pending?.change ?? 'deactivate'
  const name = pending?.user.name ?? ''
  return (
    <ConfirmDialog
      open={pending !== null}
      onOpenChange={(open) => {
        if (!open) {
          update.reset()
          onClose()
        }
      }}
      title={t(`users.${change}.title`, { name })}
      confirmLabel={t(`users.${change}.confirm`)}
      destructive={change === 'deactivate' || change === 'revoke'}
      pending={update.isPending}
      error={update.isError && !isCancelled(update.error) ? update.error : undefined}
      onConfirm={() => pending && update.mutate(pending)}
    >
      <p>{t(`users.${change}.body`, { name })}</p>
    </ConfirmDialog>
  )
}
