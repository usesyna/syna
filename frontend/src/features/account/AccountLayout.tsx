import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router'
import { Page } from '@/components/Page'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { TwoStepConfirmProvider } from './confirmation'

const tabClasses = cn(
  'relative inline-flex h-9 shrink-0 items-center text-sm font-medium whitespace-nowrap text-fg-subtle hover:text-fg',
  'aria-[current=page]:font-semibold aria-[current=page]:text-fg',
  'aria-[current=page]:after:absolute aria-[current=page]:after:inset-x-0 aria-[current=page]:after:-bottom-px aria-[current=page]:after:h-0.5 aria-[current=page]:after:bg-fg',
)

/** Account pages: who you are, how you sign in and stay safe, and your access tokens. */
export function AccountLayout() {
  const { t } = useTranslation('account')
  return (
    <Page title={t('title')}>
      <nav
        aria-label={t('tabs.label')}
        className="-mt-4 flex gap-5 overflow-x-auto border-b border-border"
      >
        <NavLink to={paths.account} end className={tabClasses}>
          {t('tabs.profile')}
        </NavLink>
        <NavLink to={paths.security} className={tabClasses}>
          {t('tabs.security')}
        </NavLink>
        <NavLink to={paths.tokens} className={tabClasses}>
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
