import { useMutation, useQueryClient } from '@tanstack/react-query'
import { UserPlus, Users } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useLevels, useMe } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useToast } from '@/lib/toast'
import { peopleKeys, useInvites, useMembers } from './api'
import type { Invite } from './api'
import { InviteDialog } from './InviteDialog'

export function PeoplePage() {
  const { t } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('title'))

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
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const me = useMe().data
  const isAdmin = isAdminRole(workspace.role)
  const members = useMembers(workspace.id)
  const invites = useInvites(workspace.id, isAdmin)
  const levels = useLevels(workspace.id)
  const [inviting, setInviting] = useState(false)

  const levelOf = (rank: number) => levels.data?.find((level) => level.rank === rank)

  return (
    <Page
      title={t('title')}
      lead={t('lead', { workspace: label })}
      actions={
        isAdmin ? (
          <Button variant="primary" onClick={() => setInviting(true)}>
            <UserPlus aria-hidden />
            {t('invite')}
          </Button>
        ) : undefined
      }
    >
      <section aria-labelledby="members-title">
        <h2 id="members-title" className="mb-2 font-display text-xl font-semibold tracking-heading">
          {t('members')}
        </h2>
        {members.isError ? (
          <LoadError error={members.error} onRetry={members.refetch} className="p-0 sm:p-0" />
        ) : (
          <div className="relative overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('name')}</TableHead>
                  <TableHead>{t('role')}</TableHead>
                  <TableHead>{t('clearance')}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {members.isPending ? (
                  <SkeletonRows columns={3} />
                ) : (
                  members.data.map((member) => {
                    const level = levelOf(member.clearance_rank)
                    return (
                      <TableRow key={member.user_id}>
                        <TableCell className="py-2">
                          <span className="flex items-center gap-2.5">
                            <Avatar name={member.name} decorative />
                            <span className="grid leading-snug">
                              <span className="font-medium text-fg">
                                {member.name}
                                {member.user_id === me?.user.id ? (
                                  <span className="ml-1.5 font-regular text-fg-subtle">
                                    ({t('you')})
                                  </span>
                                ) : null}
                              </span>
                              <span className="text-xs text-fg-subtle">{member.email}</span>
                            </span>
                          </span>
                        </TableCell>
                        <TableCell>
                          <span className="flex items-center gap-2">
                            {tCommon(`roles.${member.role}`)}
                            {member.status === 'suspended' ? (
                              <Badge tone="warning">{t('suspended')}</Badge>
                            ) : null}
                          </span>
                        </TableCell>
                        <TableCell>
                          {member.role === 'owner' ? (
                            t('everything')
                          ) : level ? (
                            <LevelTag level={level} />
                          ) : null}
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      {isAdmin && (invites.isPending || (invites.data?.length ?? 0) > 0 || invites.isError) ? (
        <section aria-labelledby="invites-title" className="mt-10">
          <h2 id="invites-title" className="font-display text-xl font-semibold tracking-heading">
            {t('pending')}
          </h2>
          <p className="mb-2 text-sm text-fg-subtle">{t('pendingHelp')}</p>
          {invites.isError ? (
            <LoadError error={invites.error} onRetry={invites.refetch} className="p-0 sm:p-0" />
          ) : (
            <div className="relative overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('email')}</TableHead>
                    <TableHead>{t('role')}</TableHead>
                    <TableHead>{t('expires')}</TableHead>
                    <TableHead>
                      <span className="sr-only">{t('withdraw')}</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {invites.isPending ? (
                    <SkeletonRows columns={4} />
                  ) : (
                    invites.data.map((invite) => (
                      <InviteRow key={invite.id} invite={invite} workspaceId={workspace.id} />
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          )}
        </section>
      ) : null}

      {isAdmin ? (
        <InviteDialog
          workspace={workspace}
          workspaceLabel={label}
          open={inviting}
          onOpenChange={setInviting}
        />
      ) : null}
    </Page>
  )
}

function InviteRow({ invite, workspaceId }: { invite: Invite; workspaceId: string }) {
  const { t, i18n } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const notify = useToast()
  const withdraw = useMutation({
    mutationFn: () =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/invites/{invite_id}', {
          params: { path: { workspace_id: workspaceId, invite_id: invite.id } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: peopleKeys.invites(workspaceId) })
      notify({ title: t('withdrawn', { email: invite.email }) })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })
  const expires = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(
    new Date(invite.expires_at),
  )
  return (
    <TableRow>
      <TableCell className="font-medium text-fg">{invite.email}</TableCell>
      <TableCell>{tCommon(`roles.${invite.role}`)}</TableCell>
      <TableCell variant="date">{expires}</TableCell>
      <TableCell className="text-right">
        <Button
          size="sm"
          variant="ghost"
          loading={withdraw.isPending}
          aria-label={t('withdrawLabel', { email: invite.email })}
          onClick={() => withdraw.mutate()}
        >
          {t('withdraw')}
        </Button>
      </TableCell>
    </TableRow>
  )
}

function SkeletonRows({ columns }: { columns: number }) {
  return (
    <>
      {[0, 1].map((row) => (
        <TableRow key={row} aria-hidden>
          {Array.from({ length: columns }, (_, column) => (
            <TableCell key={column} className="py-3">
              <Skeleton className={column === 0 ? 'w-40' : 'w-20'} />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  )
}
