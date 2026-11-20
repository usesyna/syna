import { useMutation, useQueryClient } from '@tanstack/react-query'
import { UserPlus, Users } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { isAdminRole, useLevels, useMe } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Avatar } from '@/components/ui/Avatar'
import { Badge, LevelShield, levelTagClasses } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { cn } from '@/lib/cn'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { GuestsSetting } from '@/features/guests/GuestsSetting'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { formatDate, formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { activeUntil } from '@/features/account/status/api'
import { PersonName } from '@/features/account/status/PersonStatus'
import { usePresence } from '@/features/conversations/api'
import type { PresenceEntry } from '@/features/conversations/api'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { peopleKeys, useInvites, useMembers } from './api'
import type { Invite, Member } from './api'
import { InviteDialog } from './InviteDialog'
import { MemberActions } from './MemberActions'
import { RegenerateDialog } from './RegenerateDialog'

export function PeoplePage() {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const { t: tSettings } = useTranslation('settings')
  // In a company workspace People is a section of the settings for those who manage it;
  // for every other member it is simply the list of the people they work with.
  const inSettings = workspace.kind === 'company' && isAdminRole(workspace.role)
  usePageTitle(...(inSettings ? [tSettings('title'), t('title')] : [t('title')]))

  if (workspace.kind === 'personal') {
    return (
      <Page title={t('title')}>
        <EmptyState
          icon={Users}
          titleAs="h2"
          title={t('personal.title')}
          description={t('personal.body')}
        />
      </Page>
    )
  }
  return <CompanyPeople />
}

function CompanyPeople() {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const isAdmin = isAdminRole(workspace.role)
  const [inviting, setInviting] = useState(false)

  const content = (
    <>
      <MembersSection />
      {isAdmin ? <InvitesSection /> : null}
      {isAdmin ? <GuestsSetting /> : null}
      {isAdmin ? (
        <InviteDialog
          workspace={workspace}
          workspaceLabel={label}
          open={inviting}
          onOpenChange={setInviting}
        />
      ) : null}
    </>
  )

  if (!isAdmin) {
    return (
      <SettingsPage title={t('title')} lead={t('lead', { workspace: label })}>
        {content}
      </SettingsPage>
    )
  }
  // For owners and admins, People is where members are invited and managed.
  return (
    <SettingsPage
      title={t('title')}
      lead={t('leadAdmin', { workspace: label })}
      actions={
        <Button variant="primary" onClick={() => setInviting(true)}>
          <UserPlus aria-hidden />
          {t('invite')}
        </Button>
      }
    >
      <RolesExplained />
      {content}
    </SettingsPage>
  )
}

/** What each role can do and what a clearance means, in plain words. */
function RolesExplained() {
  const { t } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  return (
    <details className="group mb-8 rounded-md border border-border bg-subtle px-4 py-3 text-sm">
      <summary className="cursor-pointer font-semibold text-fg">{t('explain.summary')}</summary>
      <dl className="mt-3 grid gap-2 sm:grid-cols-[8rem_1fr]">
        {(['owner', 'admin', 'editor', 'viewer'] as const).map((role) => (
          <div key={role} className="contents">
            <dt className="font-semibold text-fg">{tCommon(`roles.${role}`)}</dt>
            <dd className="text-fg-muted">{t(`roleHelp.${role}`)}</dd>
          </div>
        ))}
        <div className="contents">
          <dt className="font-semibold text-fg">{t('clearance')}</dt>
          <dd className="text-fg-muted">{t('explain.clearance')}</dd>
        </div>
      </dl>
    </details>
  )
}

function MembersSection() {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const me = useMe().data
  const members = useMembers(workspace.id)
  const presence = usePresence(workspace.id).data
  const shown = new Map(presence?.map((entry) => [entry.user_id, entry]))
  const narrow = useMediaQuery(NARROW_SCREEN)
  const isAdmin = isAdminRole(workspace.role)

  return (
    <section aria-labelledby="members-title">
      <h2 id="members-title" className="mb-2 font-display text-xl font-semibold tracking-heading">
        {t('members')}
      </h2>
      {members.isPending ? (
        <ListLoading rows={3} />
      ) : members.isError ? (
        <LoadError error={members.error} onRetry={members.refetch} className="p-0 sm:p-0" />
      ) : narrow ? (
        <StackedList>
          {members.data.map((member) => (
            <StackedItem
              key={member.user_id}
              title={
                <MemberName
                  member={member}
                  isSelf={member.user_id === me?.user.id}
                  shown={shown.get(member.user_id)}
                />
              }
              actions={
                isAdmin ? (
                  <MemberActions
                    workspace={workspace}
                    member={member}
                    members={members.data}
                    isSelf={member.user_id === me?.user.id}
                  />
                ) : undefined
              }
            >
              <StackedField label={t('role')}>
                <MemberRole member={member} />
              </StackedField>
              <StackedField label={t('clearance')}>
                <MemberClearance member={member} />
              </StackedField>
            </StackedItem>
          ))}
        </StackedList>
      ) : (
        <div className="relative overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('name')}</TableHead>
                <TableHead>{t('role')}</TableHead>
                <TableHead>{t('clearance')}</TableHead>
                {isAdmin ? (
                  <TableHead>
                    <span className="sr-only">{t('actions.column')}</span>
                  </TableHead>
                ) : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {members.data.map((member) => (
                <TableRow key={member.user_id}>
                  <TableCell className="py-2">
                    <MemberName
                      member={member}
                      isSelf={member.user_id === me?.user.id}
                      shown={shown.get(member.user_id)}
                    />
                  </TableCell>
                  <TableCell>
                    <MemberRole member={member} />
                  </TableCell>
                  <TableCell>
                    <MemberClearance member={member} />
                  </TableCell>
                  {isAdmin ? (
                    <TableCell className="w-10 text-right">
                      <MemberActions
                        workspace={workspace}
                        member={member}
                        members={members.data}
                        isSelf={member.user_id === me?.user.id}
                      />
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  )
}

function MemberName({
  member,
  isSelf,
  shown,
}: {
  member: Member
  isSelf: boolean
  /** Presence, status and pause, as everyone in the workspace sees them. */
  shown?: PresenceEntry
}) {
  const { t } = useTranslation('people')
  const paused = activeUntil(shown?.notifications_paused_until)
  return (
    <span className="flex min-w-0 items-center gap-2.5">
      <span className="relative inline-flex shrink-0">
        <Avatar name={member.name} userId={member.user_id} decorative />
        {shown ? (
          <PresenceDot
            presence={shown.presence}
            paused={Boolean(paused)}
            className="absolute -right-0.5 -bottom-0.5"
          />
        ) : null}
      </span>
      <span className="grid min-w-0 leading-snug">
        <span className="flex min-w-0 items-center gap-1.5 font-medium text-fg">
          <PersonName name={member.name} status={currentStatus(shown?.status)} />
          {isSelf ? (
            <span className="shrink-0 font-regular text-fg-subtle">({t('you')})</span>
          ) : null}
        </span>
        <span className="truncate text-xs text-fg-subtle">{member.email}</span>
      </span>
    </span>
  )
}

/** A status past its end is gone, even before the next refresh says so. */
function currentStatus(status: PresenceEntry['status'] | undefined) {
  return status && !(status.expires_at && Date.parse(status.expires_at) < Date.now())
    ? status
    : null
}

function MemberRole({ member }: { member: Member }) {
  const { t } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  return (
    <span className="flex flex-wrap items-center gap-2">
      {tCommon(`roles.${member.role}`)}
      {member.status === 'suspended' ? <Badge tone="warning">{t('suspended')}</Badge> : null}
      {member.account_active ? null : <Badge tone="warning">{t('deactivated')}</Badge>}
    </span>
  )
}

function MemberClearance({ member }: { member: Member }) {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const level = useLevels(workspace.id).data?.find((item) => item.rank === member.clearance_rank)
  if (member.role === 'owner') {
    return (
      <span className={cn(levelTagClasses, 'bg-muted text-fg-muted')}>
        <LevelShield fill={3} />
        {t('everything')}
      </span>
    )
  }
  return level ? <LevelTag level={level} /> : null
}

function InvitesSection() {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const invites = useInvites(workspace.id)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [withdrawing, setWithdrawing] = useState<Invite | null>(null)
  const [regenerating, setRegenerating] = useState<Invite | null>(null)

  return (
    <section aria-labelledby="invites-title" className="mt-10">
      <h2 id="invites-title" className="font-display text-xl font-semibold tracking-heading">
        {t('pending')}
      </h2>
      <p className="mb-2 text-sm text-fg-subtle">{t('pendingHelp')}</p>
      {invites.isPending ? (
        <ListLoading rows={2} />
      ) : invites.isError ? (
        <LoadError error={invites.error} onRetry={invites.refetch} className="p-0 sm:p-0" />
      ) : invites.data.length === 0 ? (
        <p className="border-y border-border py-3 text-sm text-fg-muted">{t('noPending')}</p>
      ) : narrow ? (
        <StackedList>
          {invites.data.map((invite) => (
            <StackedItem
              key={invite.id}
              title={<span className="font-medium text-fg">{invite.email}</span>}
              actions={
                <>
                  <RegenerateButton invite={invite} onClick={() => setRegenerating(invite)} />
                  <WithdrawButton invite={invite} onClick={() => setWithdrawing(invite)} />
                </>
              }
            >
              <StackedField label={t('role')}>
                <InviteAccess invite={invite} />
              </StackedField>
              <StackedField label={t('expires')}>
                <Expiry invite={invite} />
              </StackedField>
            </StackedItem>
          ))}
        </StackedList>
      ) : (
        <div className="relative overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('email')}</TableHead>
                <TableHead>{t('joinsAs')}</TableHead>
                <TableHead>{t('invitedBy')}</TableHead>
                <TableHead>{t('expires')}</TableHead>
                <TableHead>
                  <span className="sr-only">{t('withdraw')}</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {invites.data.map((invite) => (
                <TableRow key={invite.id}>
                  <TableCell className="font-medium text-fg">{invite.email}</TableCell>
                  <TableCell>
                    <InviteAccess invite={invite} />
                  </TableCell>
                  <TableCell className="text-fg-muted">{invite.invited_by_name ?? ''}</TableCell>
                  <TableCell>
                    <Expiry invite={invite} />
                  </TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    <RegenerateButton invite={invite} onClick={() => setRegenerating(invite)} />
                    <WithdrawButton invite={invite} onClick={() => setWithdrawing(invite)} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <WithdrawDialog invite={withdrawing} onClose={() => setWithdrawing(null)} />
      <RegenerateDialog invite={regenerating} onClose={() => setRegenerating(null)} />
    </section>
  )
}

function InviteAccess({ invite }: { invite: Invite }) {
  const { t } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const level = useLevels(workspace.id).data?.find((item) => item.rank === invite.clearance_rank)
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      {tCommon(`roles.${invite.role}`)}
      {level ? <LevelTag level={level} /> : null}
      {invite.projects.length > 0 ? (
        <span className="text-xs text-fg-subtle">
          {t('withProjects', { count: invite.projects.length })}
        </span>
      ) : null}
    </span>
  )
}

function Expiry({ invite }: { invite: Invite }) {
  const { i18n } = useTranslation('people')
  // The time of the first render is close enough to tell an expiry that is near.
  const [now] = useState(() => Date.now())
  const soon = new Date(invite.expires_at).getTime() - now < 2 * 86_400_000
  return (
    <time
      dateTime={invite.expires_at}
      title={formatDate(invite.expires_at, i18n.language)}
      className={
        soon ? 'font-semibold text-accent-text tabular-nums' : 'text-fg-muted tabular-nums'
      }
    >
      {formatRelative(invite.expires_at, i18n.language, now)}
    </time>
  )
}

function RegenerateButton({ invite, onClick }: { invite: Invite; onClick: () => void }) {
  const { t } = useTranslation('people')
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-label={t('regenerate.label', { email: invite.email })}
      onClick={onClick}
    >
      {t('regenerate.button')}
    </Button>
  )
}

function WithdrawButton({ invite, onClick }: { invite: Invite; onClick: () => void }) {
  const { t } = useTranslation('people')
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-label={t('withdrawLabel', { email: invite.email })}
      onClick={onClick}
    >
      {t('withdraw')}
    </Button>
  )
}

function WithdrawDialog({ invite, onClose }: { invite: Invite | null; onClose: () => void }) {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const withdraw = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/invites/{invite_id}', {
          params: { path: { workspace_id: workspace.id, invite_id: id } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspace.id) })
      notify({ title: t('withdrawn', { email: invite?.email ?? '' }) })
      onClose()
    },
  })
  return (
    <ConfirmDialog
      open={invite !== null}
      onOpenChange={(open) => {
        if (!open) {
          withdraw.reset()
          onClose()
        }
      }}
      title={t('withdrawTitle', { email: invite?.email ?? '' })}
      confirmLabel={t('withdrawConfirm')}
      destructive
      pending={withdraw.isPending}
      error={withdraw.isError ? withdraw.error : undefined}
      onConfirm={() => invite && withdraw.mutate(invite.id)}
    >
      <p>{t('withdrawBody')}</p>
    </ConfirmDialog>
  )
}
