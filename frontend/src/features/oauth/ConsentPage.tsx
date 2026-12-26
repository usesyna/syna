import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { mayDo, useMe, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { isCancelled, TwoStepConfirmProvider, useConfirmed } from '@/features/account/confirmation'
import { ReviewList } from '@/features/account/TokenForm'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { lastWorkspace, paths } from '@/lib/paths'
import { consentReview, conversationsNote, linkReview } from './review'
import { ALL_WORKSPACES, approvalWorkspace } from './workspaceChoice'

type OAuthRequest = Schemas['OAuthRequestOut']
type Access = 'read' | 'write'

/**
 * An MCP client asks to connect: the person chooses what it reaches, as for an access token,
 * and the browser goes back to the client with a code, or with a refusal.
 */
export function ConsentPage() {
  const [params] = useSearchParams()
  const requestId = params.get('request') ?? ''
  const request = useQuery({
    queryKey: ['oauth', 'requests', requestId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/oauth/requests/{request_id}', {
          params: { path: { request_id: requestId } },
        }),
      ),
    enabled: requestId !== '',
    retry: false,
  })

  // Approving takes one click: never inside a frame another page could lay over it.
  if (window.self !== window.top) return <Gone framed />
  if (requestId === '') return <Gone />
  if (request.isPending) return <AuthLoading />
  if (request.isError) {
    if (isApiError(request.error, 404) || isApiError(request.error, 422)) return <Gone />
    return <LoadError error={request.error} onRetry={request.refetch} />
  }
  return (
    <TwoStepConfirmProvider>
      <Consent requestId={requestId} request={request.data} />
    </TwoStepConfirmProvider>
  )
}

function Gone({ framed = false }: { framed?: boolean }) {
  const { t } = useTranslation('oauth')
  return (
    <AuthLayout
      title={t('gone.title')}
      documentTitle={t('documentTitle')}
      lead={framed ? t('gone.framed') : t('gone.body')}
    >
      <Button asChild variant="primary">
        <Link to={paths.root}>{t('gone.home')}</Link>
      </Button>
    </AuthLayout>
  )
}

function Consent({ requestId, request }: { requestId: string; request: OAuthRequest }) {
  const { t } = useTranslation('oauth')
  const { t: tAccount } = useTranslation('account')
  const me = useMe().data
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  const confirmed = useConfirmed()
  const [chosenWorkspace, setChosenWorkspace] = useState<string>(
    () => workspaces.find((item) => item.slug === lastWorkspace())?.id ?? ALL_WORKSPACES,
  )
  const [access, setAccess] = useState<Access>('read')
  const [conversations, setConversations] = useState(false)

  const workspace = workspaces.find((item) => item.id === chosenWorkspace)
  const limitedTo = approvalWorkspace(chosenWorkspace, workspaces)
  // The chosen workspace is no longer the person's: never fall back to all of them.
  const chooseAgain = limitedTo === undefined
  const path = { params: { path: { request_id: requestId } } }
  const approve = useMutation({
    // With two-step verification on, the API may ask for a fresh code first: the same request
    // is sent again once the person has confirmed.
    mutationFn: (body: Schemas['OAuthApproval']) =>
      confirmed(() =>
        unwrap(api.POST('/api/v1/oauth/requests/{request_id}/approve', { ...path, body })),
      ),
    onSuccess: ({ redirect_to }) => window.location.assign(redirect_to),
  })
  const deny = useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/oauth/requests/{request_id}/deny', path)),
    onSuccess: ({ redirect_to }) => window.location.assign(redirect_to),
  })

  const failure = approve.error ?? deny.error
  if (isApiError(failure, 404) && failure.code === 'oauth.request_not_found') return <Gone />

  const link = request.linked_server
  const lines = (link ? linkReview : consentReview)({
    readOnly: access === 'read',
    conversations,
    workspace: workspace ? label(workspace) : null,
  })
  const client = request.client_name
  const pending = approve.isPending || deny.isPending || approve.isSuccess || deny.isSuccess

  return (
    <AuthLayout
      wide
      title={t(link ? 'link.title' : 'title', { client })}
      documentTitle={t('documentTitle')}
      lead={t(link ? 'link.lead' : 'lead', { client })}
    >
      <div className="grid gap-5">
        <section className="paper rounded-lg px-4 py-3">
          <p className="text-sm text-fg-muted">{t('sentTo')}</p>
          <p className="font-mono text-base font-semibold break-all">{request.redirect_origin}</p>
          {request.local_app ? (
            <p className="mt-1 text-sm font-medium text-warning-text">{t('localApp')}</p>
          ) : null}
          <p className="mt-1 text-xs leading-snug text-fg-subtle">
            {t('sentToHelp', { origin: request.redirect_origin })}
          </p>
        </section>

        {failure && !isCancelled(failure) ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}

        <FormField label={tAccount('create.workspace')} help={tAccount('create.workspaceHelp')}>
          <Select
            value={chooseAgain ? '' : chosenWorkspace}
            onChange={(event) => setChosenWorkspace(event.target.value)}
          >
            {chooseAgain ? (
              <option value="" disabled>
                {t('chooseWorkspace')}
              </option>
            ) : null}
            <option value={ALL_WORKSPACES}>{tAccount('create.allWorkspaces')}</option>
            {workspaces.map((item) => (
              <option key={item.id} value={item.id} disabled={!mayDo(item, 'connect_apps')}>
                {label(item)}
                {mayDo(item, 'connect_apps') ? null : ` (${tAccount('create.notAllowed')})`}
              </option>
            ))}
          </Select>
        </FormField>
        {chooseAgain ? <FormAlert>{t('workspaceGone')}</FormAlert> : null}

        <fieldset className="grid gap-1.5">
          <legend className="mb-1.5 text-sm font-semibold">{tAccount('create.access')}</legend>
          <SegmentedControl<Access>
            label={tAccount('create.access')}
            value={access}
            onValueChange={setAccess}
            className="justify-self-start"
            options={[
              { value: 'read', label: tAccount('create.readOnly') },
              { value: 'write', label: tAccount('create.readWrite') },
            ]}
          />
          <p className="text-xs leading-snug text-fg-subtle">
            {link
              ? t(access === 'read' ? 'link.readHelp' : 'link.writeHelp')
              : access === 'read'
                ? tAccount('create.readOnlyHelp')
                : tAccount('create.readWriteHelp')}
          </p>
        </fieldset>

        {link ? null : (
          <fieldset className="grid gap-1.5">
            <legend className="mb-1.5 text-sm font-semibold">
              {tAccount('create.conversations')}
            </legend>
            <Switch
              label={tAccount('create.conversationsLabel')}
              checked={conversations}
              onCheckedChange={setConversations}
            />
            <p className="text-xs leading-snug text-fg-subtle">
              {t(conversationsNote(access === 'read', conversations))}
            </p>
          </fieldset>
        )}

        <div className="grid gap-3">
          <ReviewList
            title={t('review.can.title')}
            tone="can"
            items={lines.can.map((line) => t(`review.can.${line.key}`, line.params ?? {}))}
          />
          <ReviewList
            title={t('review.cannot.title')}
            tone="cannot"
            items={lines.cannot.map((key) => t(`review.cannot.${key}`))}
          />
        </div>

        <p className="text-sm text-fg-muted">
          {t(link ? 'link.stays' : 'staysConnected')}
          {me ? ` ${t('signedInAs', { email: me.user.email })}` : ''}
        </p>

        <div className="flex flex-wrap justify-end gap-2">
          <Button disabled={pending} loading={deny.isPending} onClick={() => deny.mutate()}>
            {t('deny')}
          </Button>
          <Button
            variant="primary"
            disabled={pending || chooseAgain}
            loading={approve.isPending}
            onClick={() => {
              if (limitedTo === undefined) return
              approve.mutate({
                workspace_id: limitedTo,
                read_only: access === 'read',
                include_conversations: conversations,
              })
            }}
          >
            {t('allow')}
          </Button>
        </div>
      </div>
    </AuthLayout>
  )
}
