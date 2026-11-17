import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router'
import { Page } from '@/components/Page'
import { capturePaths } from '@/features/capture/paths'
import { navTabClasses } from '@/components/ui/Tabs'
import { paths } from '@/lib/paths'
import { TwoStepConfirmProvider } from './confirmation'

/** Account pages: who you are, how you sign in and stay safe, and your access tokens. */
export function AccountLayout() {
  const { t } = useTranslation('account')
  return (
    <Page title={t('title')}>
      <nav
        aria-label={t('tabs.label')}
        className="-mt-4 flex gap-5 overflow-x-auto border-b border-border"
      >
        <NavLink to={paths.account} end className={navTabClasses}>
          {t('tabs.profile')}
        </NavLink>
        <NavLink to={paths.security} className={navTabClasses}>
          {t('tabs.security')}
        </NavLink>
        <NavLink to={capturePaths.settings} className={navTabClasses}>
          {t('tabs.capture')}
        </NavLink>
        <NavLink to={paths.notificationSettings} className={navTabClasses}>
          {t('tabs.notifications')}
        </NavLink>
        <NavLink to={paths.tokens} className={navTabClasses}>
          {t('tabs.tokens')}
        </NavLink>
      </nav>
      <div className="pt-8">
        {/* Creating a token and changing the password may ask for a code: one dialog serves both. */}
        <TwoStepConfirmProvider>
          <Outlet />
        </TwoStepConfirmProvider>
      </div>
    </Page>
  )
}
