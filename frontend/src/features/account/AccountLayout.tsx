import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router'
import { Page } from '@/components/Page'
import { navTabClasses } from '@/components/ui/Tabs'
import { paths } from '@/lib/paths'

/** Account pages: who you are, how Syna looks for you, and your access tokens. */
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
        <NavLink to={paths.tokens} className={navTabClasses}>
          {t('tabs.tokens')}
        </NavLink>
      </nav>
      <div className="pt-8">
        <Outlet />
      </div>
    </Page>
  )
}
