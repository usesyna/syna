import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet } from 'react-router'
import { useMe } from '@/api/hooks'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'

const tabClasses = cn(
  'relative inline-flex h-9 shrink-0 items-center text-sm font-medium whitespace-nowrap text-fg-subtle hover:text-fg',
  'aria-[current=page]:font-semibold aria-[current=page]:text-fg',
  'aria-[current=page]:after:absolute aria-[current=page]:after:inset-x-0 aria-[current=page]:after:-bottom-px aria-[current=page]:after:h-0.5 aria-[current=page]:after:bg-fg',
)

/** Instance administration: only for instance admins. */
export function AdminLayout() {
  const me = useMe().data
  if (!me?.user.is_instance_admin) return <NotAllowed />
  return <Outlet />
}

function NotAllowed() {
  const { t } = useTranslation('admin')
  usePageTitle(t('title'))
  return (
    <Page title={t('title')}>
      <EmptyState
        icon={Lock}
        titleAs="h2"
        title={t('forbidden.title')}
        description={t('forbidden.body')}
      />
    </Page>
  )
}

interface AdminPageProps {
  title: string
  lead?: ReactNode
  actions?: ReactNode
  children?: ReactNode
}

/** A page of instance administration: the section tabs, the page, and what the role does not give. */
export function AdminPage({ title, lead, actions, children }: AdminPageProps) {
  const { t } = useTranslation('admin')
  usePageTitle(t('title'), title)
  return (
    <>
      <div className="mx-auto w-full max-w-200 px-5 pt-4 sm:px-10 sm:pt-6">
        <nav
          aria-label={t('nav.label')}
          className="flex gap-5 overflow-x-auto border-b border-border"
        >
          <NavLink to={paths.admin()} end className={tabClasses}>
            {t('nav.users')}
          </NavLink>
          <NavLink to={paths.admin('sign-in')} className={tabClasses}>
            {t('nav.signIn')}
          </NavLink>
          <NavLink to={paths.admin('status')} className={tabClasses}>
            {t('nav.status')}
          </NavLink>
          <NavLink to={paths.admin('usage')} className={tabClasses}>
            {t('nav.usage')}
          </NavLink>
          <NavLink to={paths.admin('activity')} className={tabClasses}>
            {t('nav.activity')}
          </NavLink>
        </nav>
      </div>
      <Page
        eyebrow={<span>{t('title')}</span>}
        title={title}
        lead={lead}
        actions={actions}
        className="pt-6 sm:pt-8"
      >
        <p className="mb-8 flex items-start gap-2 rounded-md border border-border bg-subtle px-3 py-2.5 text-sm text-fg-muted">
          <Lock aria-hidden className="mt-0.5 text-fg-subtle" />
          {t('noContent')}
        </p>
        {children}
      </Page>
    </>
  )
}
