import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { DEFAULT_NAMES, defaultLevelKey } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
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
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useToast } from '@/lib/toast'
import { CreateTokenDialog } from './CreateTokenDialog'
import { isExpired, tokenKeys, useTokens } from './tokens'
import type { Token } from './tokens'

export function TokensPage() {
  const { t } = useTranslation('account')
  const tokens = useTokens()
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<Token | null>(null)
  usePageTitle(t('title'), t('tokens.title'))

  const createButton = (
    <Button variant="primary" onClick={() => setCreating(true)}>
      <Plus aria-hidden />
      {t('tokens.create')}
    </Button>
  )

  return (
    <section aria-labelledby="tokens-title">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-(--measure)">
          <h2 id="tokens-title" className="font-display text-xl font-semibold tracking-heading">
            {t('tokens.title')}
          </h2>
          <p className="mt-1 text-fg-muted">{t('tokens.lead')}</p>
          <p className="mt-2 text-sm text-fg-subtle">{t('tokens.warning')}</p>
        </div>
        {tokens.data?.length ? createButton : null}
      </div>

      <div className="mt-6">
        {tokens.isPending ? (
          <div aria-busy className="grid gap-4 py-2">
            <Skeleton className="w-2/3" />
            <Skeleton className="w-1/2" />
          </div>
        ) : tokens.isError ? (
          <LoadError error={tokens.error} onRetry={tokens.refetch} className="p-0 sm:p-0" />
        ) : tokens.data.length === 0 ? (
          <EmptyState
            icon={KeyRound}
            titleAs="h3"
            title={t('tokens.emptyTitle')}
            description={t('tokens.emptyBody')}
            actions={createButton}
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <div className="relative overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('tokens.name')}</TableHead>
                  <TableHead>{t('tokens.access')}</TableHead>
                  <TableHead>{t('tokens.scope')}</TableHead>
                  <TableHead>{t('tokens.lastUsed')}</TableHead>
                  <TableHead>{t('tokens.expires')}</TableHead>
                  <TableHead>
                    <span className="sr-only">{t('tokens.revoke')}</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tokens.data.map((token) => (
                  <TokenRow key={token.id} token={token} onRevoke={() => setRevoking(token)} />
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </div>

      <CreateTokenDialog open={creating} onOpenChange={setCreating} />
      <RevokeDialog token={revoking} onClose={() => setRevoking(null)} />
    </section>
  )
}

function TokenRow({ token, onRevoke }: { token: Token; onRevoke: () => void }) {
  const { t, i18n } = useTranslation('account')
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  const date = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(new Date(value))

  const workspace = workspaces.find((item) => item.id === token.workspace_id)
  const scope = [
    token.workspace_id === null
      ? t('tokens.allWorkspaces')
      : workspace
        ? label(workspace)
        : t('tokens.unknownWorkspace'),
    token.project_ids ? t('tokens.projects', { count: token.project_ids.length }) : null,
  ]
    .filter(Boolean)
    .join(', ')

  return (
    <TableRow>
      <TableCell className="font-semibold text-fg">{token.name}</TableCell>
      <TableCell>
        <Badge tone={token.read_only ? 'neutral' : 'info'}>
          {token.read_only ? t('tokens.readOnly') : t('tokens.readWrite')}
        </Badge>
      </TableCell>
      <TableCell className="text-fg-muted">
        {scope}
        {token.max_level_rank !== null ? (
          <MaxLevel rank={token.max_level_rank} workspaceId={token.workspace_id} />
        ) : null}
        {token.include_conversations ? <>, {t('tokens.withConversations')}</> : null}
      </TableCell>
      <TableCell variant="date">
        {token.last_used_at ? date(token.last_used_at) : t('tokens.never')}
      </TableCell>
      <TableCell variant="date">
        {isExpired(token) ? (
          <Badge tone="warning">{t('tokens.expired')}</Badge>
        ) : token.expires_at ? (
          date(token.expires_at)
        ) : (
          t('tokens.noExpiry')
        )}
      </TableCell>
      <TableCell className="text-right">
        <Button
          size="sm"
          variant="ghost"
          aria-label={t('tokens.revokeLabel', { name: token.name })}
          onClick={onRevoke}
        >
          {t('tokens.revoke')}
        </Button>
      </TableCell>
    </TableRow>
  )
}

/** "up to Internal": the level of the token's workspace, or the default level of that rank. */
function MaxLevel({ rank, workspaceId }: { rank: number; workspaceId: string | null }) {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const levels = useLevels(workspaceId ?? undefined)
  const level = levels.data?.find((item) => item.rank === rank)
  const key = defaultLevelKey({ rank, name: level?.name ?? DEFAULT_NAMES[rank] ?? '' })
  const name = level && !key ? level.name : key ? tCommon(`levels.${key}`) : String(rank)
  return <>, {t('tokens.upTo', { level: name })}</>
}

function RevokeDialog({ token, onClose }: { token: Token | null; onClose: () => void }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const revoke = useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE('/api/v1/auth/tokens/{token_id}', { params: { path: { token_id: id } } })),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: tokenKeys.all })
      notify({ title: t('tokens.revoked', { name: token?.name ?? '' }) })
      onClose()
    },
  })
  return (
    <Dialog
      open={token !== null}
      onOpenChange={(open) => {
        if (!open) {
          revoke.reset()
          onClose()
        }
      }}
    >
      <DialogContent>
        <DialogHeader title={t('tokens.revokeTitle', { name: token?.name ?? '' })} />
        <DialogBody>
          <DialogDescription>{t('tokens.revokeBody')}</DialogDescription>
          {revoke.isError ? <FormAlert>{errorMessage(revoke.error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('tokens.cancel')}</Button>
          </DialogClose>
          <Button
            variant="destructive"
            loading={revoke.isPending}
            onClick={() => token && revoke.mutate(token.id)}
          >
            {t('tokens.revokeConfirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
