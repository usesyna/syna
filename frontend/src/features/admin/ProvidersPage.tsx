import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Ellipsis, ExternalLink, KeyRound, Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { CopyField } from '@/components/CopyField'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Badge } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { ssoStartUrl } from '@/features/auth/sso'
import { useToast } from '@/lib/toast'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { AdminPage } from './AdminPage'
import { adminKeys, useIdentityProviders } from './api'
import type { IdentityProvider } from './api'
import { ProviderDialog } from './ProviderDialog'
import { defaultRedirectUri } from './providers'

export function ProvidersPage() {
  const { t } = useTranslation('admin')
  const providers = useIdentityProviders()
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [editing, setEditing] = useState<IdentityProvider | 'new' | null>(null)
  const [removing, setRemoving] = useState<IdentityProvider | null>(null)

  const add = (
    <Button variant="primary" onClick={() => setEditing('new')}>
      <Plus aria-hidden />
      {t('providers.add')}
    </Button>
  )
  const list = providers.data ?? []
  const redirectUri = list[0]?.redirect_uri ?? defaultRedirectUri(window.location.origin)

  return (
    <AdminPage
      title={t('providers.title')}
      lead={t('providers.lead')}
      actions={list.length > 0 ? add : undefined}
    >
      <Guide redirectUri={redirectUri} open={providers.isSuccess && list.length === 0} />
      <div className="mt-8">
        {providers.isPending ? (
          <ListLoading rows={3} />
        ) : providers.isError ? (
          <LoadError error={providers.error} onRetry={providers.refetch} className="p-0 sm:p-0" />
        ) : list.length === 0 ? (
          <EmptyState
            icon={KeyRound}
            titleAs="h2"
            title={t('providers.emptyTitle')}
            description={t('providers.emptyBody')}
            actions={add}
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : narrow ? (
          <StackedList>
            {list.map((provider) => (
              <StackedItem
                key={provider.id}
                title={<span className="font-semibold text-fg">{provider.name}</span>}
                actions={
                  <Actions
                    provider={provider}
                    onEdit={() => setEditing(provider)}
                    onRemove={() => setRemoving(provider)}
                  />
                }
              >
                <StackedField label={t('providers.status')}>
                  <Status provider={provider} />
                </StackedField>
                <StackedField label={t('providers.issuer')}>
                  <span className="break-all">{provider.issuer}</span>
                </StackedField>
                <StackedField label={t('providers.who')}>
                  <Who provider={provider} />
                </StackedField>
              </StackedItem>
            ))}
          </StackedList>
        ) : (
          <div className="relative overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('providers.name')}</TableHead>
                  <TableHead>{t('providers.issuer')}</TableHead>
                  <TableHead>{t('providers.who')}</TableHead>
                  <TableHead>{t('providers.status')}</TableHead>
                  <TableHead>
                    <span className="sr-only">{t('providers.actionsColumn')}</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.map((provider) => (
                  <TableRow key={provider.id}>
                    <TableCell className="font-semibold text-fg">{provider.name}</TableCell>
                    <TableCell className="max-w-48 truncate text-fg-muted" title={provider.issuer}>
                      {provider.issuer}
                    </TableCell>
                    <TableCell>
                      <Who provider={provider} />
                    </TableCell>
                    <TableCell>
                      <Status provider={provider} />
                    </TableCell>
                    <TableCell className="text-right whitespace-nowrap">
                      <Actions
                        provider={provider}
                        onEdit={() => setEditing(provider)}
                        onRemove={() => setRemoving(provider)}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </div>
      {/* Saving a provider may ask for a fresh code: the shared dialog serves the form. */}
      <TwoStepConfirmProvider>
        <ProviderDialog
          provider={editing === 'new' ? null : editing}
          open={editing !== null}
          onOpenChange={(open) => !open && setEditing(null)}
        />
      </TwoStepConfirmProvider>
      <RemoveDialog provider={removing} onClose={() => setRemoving(null)} />
    </AdminPage>
  )
}

function Status({ provider }: { provider: IdentityProvider }) {
  const { t } = useTranslation('admin')
  return provider.enabled ? (
    <Badge tone="success">{t('providers.enabled')}</Badge>
  ) : (
    <Badge tone="warning">{t('providers.disabled')}</Badge>
  )
}

function Who({ provider }: { provider: IdentityProvider }) {
  const { t } = useTranslation('admin')
  if (provider.allowed_domains.length === 0) {
    return <span className="text-fg-muted">{t('providers.whoInvited')}</span>
  }
  return <span className="text-fg-muted">{provider.allowed_domains.join(', ')}</span>
}

function Actions({
  provider,
  onEdit,
  onRemove,
}: {
  provider: IdentityProvider
  onEdit: () => void
  onRemove: () => void
}) {
  const { t } = useTranslation('admin')
  return (
    <span className="inline-flex items-center gap-1">
      {provider.enabled ? (
        <Button asChild size="sm" variant="ghost">
          <a
            href={ssoStartUrl(provider.id, null)}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={t('providers.testLabel', { name: provider.name })}
          >
            <ExternalLink aria-hidden />
            {t('providers.test')}
          </a>
        </Button>
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton
            label={t('providers.actions', { name: provider.name })}
            icon={<Ellipsis aria-hidden />}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={onEdit}>
            {t('providers.edit')}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem icon={<Trash2 aria-hidden />} danger onSelect={onRemove}>
            {t('providers.remove')}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </span>
  )
}

/** What to do at the identity provider, with the address it needs to be told. */
function Guide({ redirectUri, open }: { redirectUri: string; open: boolean }) {
  const { t } = useTranslation('admin')
  return (
    <details
      // Open on first visit, when there is nothing else on the page to read.
      key={String(open)}
      open={open}
      className="group rounded-md border border-border bg-subtle px-4 py-3 text-sm"
    >
      <summary className="cursor-pointer font-semibold text-fg">
        {t('providers.guide.title')}
      </summary>
      <div className="mt-3 grid gap-4">
        <ol className="grid list-decimal gap-2 pl-5 text-fg-muted marker:text-fg-subtle">
          <li>{t('providers.guide.create')}</li>
          <li>{t('providers.guide.redirect')}</li>
          <li>{t('providers.guide.copy')}</li>
          <li>{t('providers.guide.who')}</li>
          <li>{t('providers.guide.test')}</li>
        </ol>
        <div className="grid gap-1.5">
          <span className="text-sm font-semibold text-fg">
            {t('providers.guide.redirectLabel')}
          </span>
          <CopyField value={redirectUri} label={t('providers.guide.redirectLabel')} />
          <p className="text-xs text-fg-subtle">{t('providers.guide.redirectHelp')}</p>
        </div>
      </div>
    </details>
  )
}

function RemoveDialog({
  provider,
  onClose,
}: {
  provider: IdentityProvider | null
  onClose: () => void
}) {
  const { t } = useTranslation('admin')
  const queryClient = useQueryClient()
  const notify = useToast()
  const remove = useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/instance/identity-providers/{provider_id}', {
          params: { path: { provider_id: id } },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: adminKeys.providers })
      await queryClient.invalidateQueries({ queryKey: ['auth', 'status'] })
      notify({ title: t('providers.removed', { name: provider?.name ?? '' }) })
      onClose()
    },
  })
  const name = provider?.name ?? ''
  return (
    <ConfirmDialog
      open={provider !== null}
      onOpenChange={(open) => {
        if (!open) {
          remove.reset()
          onClose()
        }
      }}
      title={t('providers.removeTitle', { name })}
      confirmLabel={t('providers.removeConfirm')}
      destructive
      pending={remove.isPending}
      error={remove.isError ? remove.error : undefined}
      onConfirm={() => provider && remove.mutate(provider.id)}
    >
      <p>{t('providers.removeBody', { name })}</p>
      <p>{t('providers.removeKeep')}</p>
    </ConfirmDialog>
  )
}
