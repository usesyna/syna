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
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'
import { useTheme } from '@/lib/theme'
import type { ThemePreference } from '@/lib/theme'
import { useToast } from '@/lib/toast'
import { AccountSection } from './Section'

export function ProfilePage() {
  const { t } = useTranslation('account')
  const user = useMe().data?.user
  usePageTitle(t('title'), t('tabs.profile'))
  if (!user) return null

  return (
    <div>
      <AccountSection title={t('profile.title')} lead={t('profile.lead')}>
        {/* A new key starts the form from the saved name after it changes elsewhere. */}
        <ProfileForm key={user.name} user={user} />
      </AccountSection>
      <AccountSection title={t('language.title')} lead={t('language.lead')}>
        <LanguageChoice user={user} />
      </AccountSection>
      <AccountSection title={t('appearance.title')} lead={t('appearance.lead')}>
        <ThemeChoice />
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
        <Avatar name={user.name} size="lg" decorative />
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

function LanguageChoice({ user }: { user: User }) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const queryClient = useQueryClient()
  const notify = useToast()
  const save = useMutation({
    mutationFn: (language: Language) =>
      unwrap(api.PATCH('/api/v1/auth/me', { body: { language } })),
    onSuccess: (me) => queryClient.setQueryData(queryKeys.me, me),
    onError: (error) =>
      notify({ tone: 'error', title: t('language.notSaved'), description: errorMessage(error) }),
  })
  const current = (user.language ?? i18n.resolvedLanguage ?? 'en') as Language

  return (
    <SegmentedControl<Language>
      label={t('language.title')}
      value={SUPPORTED_LANGUAGES.includes(current) ? current : 'en'}
      onValueChange={(language) => {
        void i18n.changeLanguage(language)
        save.mutate(language)
      }}
      options={SUPPORTED_LANGUAGES.map((value) => ({
        value,
        label: <span lang={value}>{tCommon(`language.${value}`)}</span>,
      }))}
    />
  )
}

function ThemeChoice() {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { theme, setTheme } = useTheme()
  return (
    <div className="grid gap-2">
      <SegmentedControl<ThemePreference>
        label={t('appearance.title')}
        className="justify-self-start"
        value={theme}
        onValueChange={setTheme}
        options={(['light', 'dark', 'system'] as const).map((value) => ({
          value,
          label: tCommon(`theme.${value}`),
        }))}
      />
      <p className="text-sm text-fg-subtle">{t('appearance.help')}</p>
    </div>
  )
}
