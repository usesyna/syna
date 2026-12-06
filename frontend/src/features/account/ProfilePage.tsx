import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useMe } from '@/api/hooks'
import type { User } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { MeetingLinkSection } from '@/features/calls/MeetingLinkSection'
import { GoogleAccountSection } from '@/features/google/GoogleAccountSection'
import { RestoreChecklist } from '@/features/home/RestoreChecklist'
import { PhotoSection } from './avatar/PhotoSection'
import { PersonalMemorySection } from './PersonalMemorySection'
import { AccountSection } from './Section'

export function ProfilePage() {
  const { t } = useTranslation('account')
  const { t: tHome } = useTranslation('home')
  const user = useMe().data?.user
  usePageTitle(t('title'), t('tabs.profile'))
  if (!user) return null

  return (
    <div>
      <AccountSection title={t('profile.title')} lead={t('profile.lead')}>
        {/* A new key starts the form from the saved name after it changes elsewhere. */}
        <ProfileForm key={user.name} user={user} />
      </AccountSection>
      <PhotoSection user={user} />
      <PersonalMemorySection />
      <MeetingLinkSection />
      <GoogleAccountSection />
      <AccountSection title={tHome('checklist.restoreTitle')} lead={tHome('checklist.restoreLead')}>
        <RestoreChecklist />
      </AccountSection>
    </div>
  )
}

function ProfileForm({ user }: { user: User }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const [name, setName] = useState(user.name)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  const save = useMutation({
    mutationFn: (value: string) => unwrap(api.PATCH('/api/v1/auth/me', { body: { name: value } })),
    onSuccess: (me) => {
      queryClient.setQueryData(queryKeys.me, me)
      notify({ title: t('profile.saved') })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (trimmed) save.mutate(trimmed)
  }

  return (
    <div className="grid max-w-96 gap-5">
      <div className="flex items-center gap-3">
        <Avatar name={user.name} photo={user.avatar_url ?? null} size="lg" decorative />
        <p className="min-w-0 text-sm">
          <span className="block font-medium break-all text-fg">{user.email}</span>
          <span className="text-fg-subtle">{t('profile.emailHelp')}</span>
        </p>
      </div>
      <form onSubmit={submit} noValidate className="grid gap-4">
        {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
        <FormField
          label={t('profile.name')}
          help={t('profile.nameHelp')}
          error={showErrors && !trimmed ? t('profile.nameRequired') : undefined}
        >
          <Input
            value={name}
            maxLength={120}
            autoComplete="name"
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <div>
          <Button
            type="submit"
            variant="primary"
            loading={save.isPending}
            disabled={trimmed === user.name}
          >
            {t('profile.save')}
          </Button>
        </div>
      </form>
      {user.is_instance_admin ? (
        <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          <Badge tone="info">{t('profile.adminBadge')}</Badge>
          {t('profile.admin')}
        </p>
      ) : null}
    </div>
  )
}
