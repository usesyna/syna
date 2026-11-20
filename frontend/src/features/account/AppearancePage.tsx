import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useInstance, useMe } from '@/api/hooks'
import type { User } from '@/api/hooks'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'
import { settingsPaths } from '@/lib/paths'
import { TEXT_SIZES } from '@/lib/textSize'
import type { TextSize } from '@/lib/textSize'
import { useTheme } from '@/lib/theme'
import type { ThemePreference, TransparencyPreference } from '@/lib/theme'
import { useChooseLanguage } from './language'
import { AccountSection } from './Section'
import { useTextSize } from './textSize'

/**
 * Appearance and language: how Syna looks and speaks to the person. Theme and transparency
 * stay with this browser; text size and language are saved with the account. The colours and
 * the font are the server's, shown here for what they are.
 */
export function AppearancePage() {
  const { t } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const user = useMe().data?.user
  const { theme, setTheme, transparency, setTransparency } = useTheme()
  const [textSize, chooseTextSize] = useTextSize()
  if (!user) return null

  return (
    <div>
      <AccountSection title={tCommon('theme.label')} lead={t('appearancePage.themeLead')}>
        <SegmentedControl<ThemePreference>
          label={tCommon('theme.label')}
          value={theme}
          onValueChange={setTheme}
          options={(['light', 'dark', 'system'] as const).map((value) => ({
            value,
            label: tCommon(`theme.${value}`),
          }))}
        />
      </AccountSection>
      <AccountSection title={tCommon('textSize.label')} lead={t('appearancePage.textSizeLead')}>
        <SegmentedControl
          label={tCommon('textSize.label')}
          value={String(textSize)}
          onValueChange={(value) => chooseTextSize(Number(value) as TextSize)}
          options={TEXT_SIZES.map((value) => ({
            value: String(value),
            label: tCommon('textSize.option', { percent: value }),
          }))}
        />
      </AccountSection>
      <AccountSection
        title={tCommon('transparency.label')}
        lead={t('appearancePage.transparencyLead')}
      >
        <SegmentedControl<TransparencyPreference>
          label={tCommon('transparency.label')}
          value={transparency}
          onValueChange={setTransparency}
          options={(['system', 'reduced'] as const).map((value) => ({
            value,
            label: tCommon(`transparency.${value}`),
          }))}
        />
      </AccountSection>
      <AccountSection title={t('language.title')} lead={t('language.lead')}>
        <LanguageChoice user={user} />
      </AccountSection>
      <ServerLook admin={user.is_instance_admin} />
    </div>
  )
}

function LanguageChoice({ user }: { user: User }) {
  const { t, i18n } = useTranslation('account')
  const { t: tCommon } = useTranslation()
  const choose = useChooseLanguage()
  const current = (user.language ?? i18n.resolvedLanguage ?? 'en') as Language

  return (
    <SegmentedControl<Language>
      label={t('language.title')}
      value={SUPPORTED_LANGUAGES.includes(current) ? current : 'en'}
      onValueChange={choose}
      options={SUPPORTED_LANGUAGES.map((value) => ({
        value,
        label: <span lang={value}>{tCommon(`language.${value}`)}</span>,
      }))}
    />
  )
}

/** The colours and the font: the same for everyone on the server, chosen by its admins. */
function ServerLook({ admin }: { admin: boolean }) {
  const { t } = useTranslation('account')
  const { t: tAdmin } = useTranslation('admin')
  const instance = useInstance().data
  if (!instance) return null
  return (
    <AccountSection title={t('appearancePage.serverTitle')} lead={t('appearancePage.serverLead')}>
      <p className="text-sm font-medium text-fg">
        {tAdmin(`appearance.palettes.${instance.palette}`)},{' '}
        {tAdmin(`appearance.fonts.${instance.font_pair}.name`)}
      </p>
      <p className="mt-1 text-sm text-fg-muted">
        {admin ? (
          <Link
            to={settingsPaths.server('appearance')}
            className="font-semibold text-secondary-text underline-offset-2 hover:underline"
          >
            {t('appearancePage.serverOpen')}
          </Link>
        ) : (
          t('appearancePage.serverAdmins')
        )}
      </p>
    </AccountSection>
  )
}
