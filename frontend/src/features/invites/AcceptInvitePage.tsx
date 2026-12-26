import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorKey, errorMessage } from '@/api/errors'
import { queryKeys, useMe } from '@/api/hooks'
import type { Me } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'
import { isStrongEnough } from '@/lib/validation'

type InviteInfo = Schemas['InviteInfo']

/**
 * The workspace an accepted invite leads to. The invite only names the
 * workspace, so it is matched by name among the company workspaces.
 */
function joinedWorkspace(me: Me, invite: InviteInfo) {
  const companies = me.workspaces.filter((workspace) => workspace.kind === 'company')
  return companies.findLast((workspace) => workspace.name === invite.workspace_name)
}

export function AcceptInvitePage() {
  const { token = '' } = useParams()
  const me = useMe()
  const invite = useQuery({
    queryKey: ['invites', token],
    queryFn: () => unwrap(api.GET('/api/v1/auth/invites/{token}', { params: { path: { token } } })),
  })

  if (invite.isPending || me.isPending) return <AuthLoading />
  if (invite.isError) {
    if (isApiError(invite.error, 404)) return <InvalidInvite />
    return <LoadError error={invite.error} onRetry={invite.refetch} />
  }
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
  return <InviteForm token={token} invite={invite.data} me={me.data} key={me.data?.user.id} />
}

function InvalidInvite({ guest = false }: { guest?: boolean }) {
  const { t } = useTranslation('invites')
  return (
    <AuthLayout
      title={t('invalid.title')}
      documentTitle={t('documentTitle')}
      lead={guest ? t('invalid.guestBody') : t('invalid.body')}
    >
      <Button asChild variant="primary">
        <Link to={paths.root}>{t('invalid.home')}</Link>
      </Button>
    </AuthLayout>
  )
}

/** Not found, gone, or an invitation code saying it can no longer be used. */
function isGone(error: { status: number; code: string | null }): boolean {
  return (
    error.status === 404 ||
    error.status === 410 ||
    /^invite\.(expired|invalid|unavailable|no_longer|guests_)/.test(error.code ?? '')
  )
}

function InviteForm({ token, invite, me }: { token: string; invite: InviteInfo; me: Me | null }) {
  const { t, i18n } = useTranslation('invites')
  const { t: tCommon } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const signOut = useSignOut()
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [showErrors, setShowErrors] = useState(false)

  const accept = useMutation({
    mutationFn: (body: Schemas['InviteAccept']) =>
      unwrap(
        api.POST('/api/v1/auth/invites/{token}/accept', { params: { path: { token } }, body }),
      ),
    onSuccess: (data) => {
      queryClient.setQueryData(queryKeys.me, data)
      const workspace = joinedWorkspace(data, invite)
      void navigate(workspace ? paths.workspace(workspace.slug) : paths.root, { replace: true })
    },
  })

  // The invitation went stale while the page was open, such as a guest link to a channel that
  // became private or after guests were switched off: said calmly, with what to do next.
  if (accept.isError && isApiError(accept.error) && isGone(accept.error)) {
    return <InvalidInvite guest={invite.role === 'guest'} />
  }

  const role = tCommon(`roles.${invite.role}`)
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
    new Date(invite.expires_at),
  )
  // An admin has the same role in every project; anyone else may have another one in some.
  const manages = invite.role === 'owner' || invite.role === 'admin'
  const inRole = (role: string) =>
    invite.projects.filter(
      (project) => (manages ? invite.role : (project.role ?? invite.role)) === role,
    )
  const same = inRole(invite.role)
  const others = (['admin', 'editor', 'viewer'] as const)
    .map((role) => ({ role, projects: role === invite.role ? [] : inRole(role) }))
    .filter(({ projects }) => projects.length > 0)
  // No other project opens with this invitation: only the ones chosen for this person.
  const limited = !manages && !invite.all_projects
  const names = (projects: { name: string }[]) =>
    new Intl.ListFormat(i18n.language).format(projects.map((project) => project.name))
  const lead = (
    <>
      <p>
        {invite.invited_by_name
          ? t('invitedBy', { name: invite.invited_by_name, role })
          : t('invited', { role })}
      </p>
      {invite.role !== 'guest' ? (
        <p className="mt-1 text-sm">
          {[
            limited && invite.projects.length === 0 ? t('getsNothing') : null,
            // With another role in some of them, each role says its own projects.
            limited && same.length > 0
              ? t(
                  `${others.length ? 'getsApart' : 'getsOnly'}.${invite.role === 'viewer' ? 'viewer' : 'editor'}`,
                  { projects: names(same) },
                )
              : null,
            !limited && (same.length > 0 || invite.open_projects > 0 || others.length === 0)
              ? t(`gets.${invite.role}`, { count: invite.open_projects + same.length })
              : null,
            !limited && same.length > 0 ? t('getsNamed', { projects: names(same) }) : null,
            ...others.map(({ role, projects }) =>
              t(`getsApart.${role}`, { projects: names(projects) }),
            ),
            limited && others.length > 0 ? t('getsNoOther') : null,
            invite.is_external ? t('external') : null,
          ]
            .filter(Boolean)
            .join(' ')}
        </p>
      ) : null}
      <p className="mt-1 text-sm text-fg-subtle">{t('expires', { date })}</p>
    </>
  )
  const title = t('title', { workspace: invite.workspace_name })
  const documentTitle = t('documentTitle')
  const error = accept.isError ? <FormAlert>{errorMessage(accept.error)}</FormAlert> : null

  // Signed in with the invited email: one click.
  if (me && me.user.email === invite.email.toLowerCase()) {
    const member = errorKey(accept.error) === 'alreadyMember'
    const existing = joinedWorkspace(me, invite)
    return (
      <AuthLayout title={title} documentTitle={documentTitle} lead={lead}>
        <div className="grid gap-4">
          {error}
          <p className="text-sm text-fg-muted">{t('signedInAs', { email: me.user.email })}</p>
          {member && existing ? (
            <Button asChild variant="primary" size="lg">
              <Link to={paths.workspace(existing.slug)}>
                {t('open', { workspace: invite.workspace_name })}
              </Link>
            </Button>
          ) : (
            <Button
              variant="primary"
              size="lg"
              loading={accept.isPending}
              onClick={() => accept.mutate({})}
            >
              {t('join', { workspace: invite.workspace_name })}
            </Button>
          )}
        </div>
      </AuthLayout>
    )
  }

  // Signed in as somebody else: explain, and offer to switch account.
  if (me) {
    return (
      <AuthLayout
        title={t('wrongAccount.title')}
        documentTitle={documentTitle}
        lead={t('wrongAccount.body', { invited: invite.email, current: me.user.email })}
      >
        <div className="grid gap-2 sm:grid-cols-2">
          <Button
            variant="primary"
            loading={signOut.isPending}
            onClick={() => signOut.mutate(paths.invite(token))}
          >
            {t('wrongAccount.signOut')}
          </Button>
          <Button asChild>
            <Link to={paths.root}>{t('wrongAccount.stay')}</Link>
          </Button>
        </div>
        {signOut.isError ? (
          <FormAlert className="mt-4">{errorMessage(signOut.error)}</FormAlert>
        ) : null}
      </AuthLayout>
    )
  }

  // The invited email already has an account: sign in first, then come back.
  if (invite.account_exists || errorKey(accept.error) === 'accountExists') {
    return (
      <AuthLayout title={title} documentTitle={documentTitle} lead={lead}>
        <p className="mb-4 text-fg-muted">{t('existing', { email: invite.email })}</p>
        <Button asChild variant="primary" size="lg" className="w-full">
          <Link to={paths.login(paths.invite(token))}>{t('signIn')}</Link>
        </Button>
      </AuthLayout>
    )
  }

  // A new person: name and password are all it takes.
  const errors = showErrors
    ? {
        name: name.trim() ? undefined : t('nameRequired'),
        password: !password
          ? t('passwordRequired')
          : isStrongEnough(password)
            ? undefined
            : t('passwordShort'),
      }
    : {}

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim() || !isStrongEnough(password)) return
    accept.mutate({ name: name.trim(), password })
  }

  return (
    <AuthLayout title={title} documentTitle={documentTitle} lead={lead}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        {error}
        <FormField label={t('email')} help={t('emailHelp')}>
          <Input type="email" autoComplete="username" value={invite.email} readOnly />
        </FormField>
        <FormField label={t('name')} error={errors.name}>
          <Input
            autoFocus
            autoComplete="name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
          />
        </FormField>
        <FormField label={t('password')} help={t('passwordHelp')} error={errors.password}>
          <PasswordInput
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </FormField>
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={accept.isPending}
          className="mt-2"
        >
          {t('createAndJoin')}
        </Button>
      </form>
    </AuthLayout>
  )
}
