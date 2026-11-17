import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Bot, KeyRound, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { hasCapability, useInstance } from '@/api/hooks'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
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
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { lastWorkspace, paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { CreateTokenDialog } from './CreateTokenDialog'
import { TokenReach } from './TokenReach'
import { isExpired, tokenKeys, useTokens } from './tokens'
import type { Token } from './tokens'

export function TokensPage() {
  const { t } = useTranslation('account')
  const tokens = useTokens()
  const instance = useInstance()
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<Token | null>(null)
  usePageTitle(t('title'), t('tokens.title'))

  const createButton = (
    <Button variant="primary" onClick={() => setCreating(true)}>
      <Plus aria-hidden />
      {t('tokens.create')}
    </Button>
  )

  const connectLink = hasCapability(instance.data, 'mcp') ? (
    <Button asChild>
      <Link to={paths.connectAgent(lastWorkspace() ?? undefined)}>
        <Bot aria-hidden />
        {t('tokens.connect')}
      </Link>
    </Button>
  ) : null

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
        {tokens.data?.length ? (
          <div className="flex flex-wrap gap-2">
            {connectLink}
            {createButton}
          </div>
        ) : null}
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
            actions={
              <>
                {createButton}
                {connectLink}
              </>
            }
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <ul aria-label={t('tokens.list')} className="border-y border-border">
            {tokens.data.map((token) => (
              <TokenRow key={token.id} token={token} onRevoke={() => setRevoking(token)} />
            ))}
          </ul>
        )}
      </div>

      <CreateTokenDialog open={creating} onOpenChange={setCreating} />
      <RevokeDialog token={revoking} onClose={() => setRevoking(null)} />
    </section>
  )
}

function TokenRow({ token, onRevoke }: { token: Token; onRevoke: () => void }) {
  const { t, i18n } = useTranslation('account')
  const date = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(new Date(value))
  const expired = isExpired(token)

  return (
    <li className="flex flex-wrap items-start gap-x-4 gap-y-2 border-b border-border py-4 last:border-b-0">
      <div className="min-w-0 flex-1 basis-72">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-fg">{token.name}</h3>
          <Badge tone={token.read_only ? 'neutral' : 'info'}>
            {token.read_only ? t('tokens.readOnly') : t('tokens.readWrite')}
          </Badge>
          {expired ? <Badge tone="warning">{t('tokens.expired')}</Badge> : null}
        </div>
        <p className="mt-1 max-w-(--measure) text-fg-muted">
          <TokenReach token={token} />
        </p>
        <p className="mt-1.5 flex flex-wrap gap-x-3 text-xs text-fg-subtle">
          <span>
            {token.last_used_at
              ? t('tokens.lastUsed', { date: date(token.last_used_at) })
              : t('tokens.neverUsed')}
          </span>
          <span>
            {token.expires_at && !expired
              ? t('tokens.expires', { date: date(token.expires_at) })
              : expired
                ? null
                : t('tokens.noExpiry')}
          </span>
          {token.mcp_calls > 0 ? (
            <span>{t('tokens.calls', { count: token.mcp_calls })}</span>
          ) : null}
        </p>
      </div>
      <Button
        size="sm"
        variant="ghost"
        aria-label={t('tokens.revokeLabel', { name: token.name })}
        onClick={onRevoke}
      >
        {t('tokens.revoke')}
      </Button>
    </li>
  )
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
