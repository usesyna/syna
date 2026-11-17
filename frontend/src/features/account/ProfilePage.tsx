import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'
import { useTheme } from '@/lib/theme'
import type { ThemePreference } from '@/lib/theme'

export function ProfilePage() {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const { theme, setTheme } = useTheme()
  const user = useMe().data?.user
  usePageTitle(t('title'), t('tabs.profile'))
  if (!user) return null

  return (
    <div className="grid gap-10">
      <section aria-labelledby="profile-title">
        <h2 id="profile-title" className="font-display text-xl font-semibold tracking-heading">
          {t('profile.title')}
        </h2>
        <div className="mt-4 flex items-start gap-4">
          <Avatar name={user.name} size="lg" decorative />
          <dl className="grid min-w-0 gap-3 text-sm">
            <div>
              <dt className="text-xs font-semibold text-fg-subtle">{t('profile.name')}</dt>
              <dd className="font-medium text-fg">{user.name}</dd>
            </div>
            <div>
              <dt className="text-xs font-semibold text-fg-subtle">{t('profile.email')}</dt>
              <dd className="font-medium break-all text-fg">{user.email}</dd>
            </div>
          </dl>
        </div>
        {user.is_instance_admin ? (
          <p className="mt-4 flex flex-wrap items-center gap-2 text-sm text-fg-muted">
            <Badge tone="info">{t('profile.adminBadge')}</Badge>
            {t('profile.admin')}
          </p>
        ) : null}
        <p className="mt-3 text-sm text-fg-subtle">{t('profile.change')}</p>
      </section>

      <section aria-labelledby="preferences-title">
        <h2 id="preferences-title" className="font-display text-xl font-semibold tracking-heading">
          {t('preferences.title')}
        </h2>
        <p className="text-sm text-fg-subtle">{t('preferences.lead')}</p>
        <div className="mt-4 grid gap-4">
          <div className="grid gap-1.5">
            <span className="text-sm font-semibold">{t('preferences.theme')}</span>
            <SegmentedControl<ThemePreference>
              label={t('preferences.theme')}
              className="justify-self-start"
              value={theme}
              onValueChange={setTheme}
              options={(['light', 'dark', 'system'] as const).map((value) => ({
                value,
                label: tCommon(`theme.${value}`),
              }))}
            />
          </div>
          <div className="grid gap-1.5">
            <span className="text-sm font-semibold">{t('preferences.language')}</span>
            <SegmentedControl<Language>
              label={t('preferences.language')}
              className="justify-self-start"
              value={(i18n.resolvedLanguage ?? 'en') as Language}
              onValueChange={(value) => void i18n.changeLanguage(value)}
              options={SUPPORTED_LANGUAGES.map((value) => ({
                value,
                label: <span lang={value}>{tCommon(`language.${value}`)}</span>,
              }))}
            />
          </div>
        </div>
      </section>
    </div>
  )
}
