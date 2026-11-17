import { useTranslation } from 'react-i18next'
import { useEffect, useRef } from 'react'
import { NavLink, useLocation } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { navTabClasses } from '@/components/ui/Tabs'
import { paths } from '@/lib/paths'
import type { SettingsSection } from '@/lib/paths'

type Section = 'general' | 'people' | SettingsSection

const COMPANY: Section[] = [
  'general',
  'people',
  'projects',
  'access',
  'levels',
  'models',
  'sharing',
  'data',
  'emoji',
  'bots',
  'activity',
]
// A personal workspace has no roles or levels to manage; its pages can still be published.
const PERSONAL: Section[] = ['general', 'models', 'sharing', 'data']

export function settingsSections(workspace: Workspace): Section[] {
  return workspace.kind === 'personal' ? PERSONAL : COMPANY
}

function sectionPath(workspace: string, section: Section): string {
  if (section === 'general') return paths.settings(workspace)
  if (section === 'people') return paths.people(workspace)
  return paths.settings(workspace, section)
}

/** The section of a settings path, or undefined for one that doesn't exist. */
export function sectionOf(pathname: string): Section | undefined {
  const match = /\/settings(?:\/([^/]+))?/.exec(pathname)
  if (!match) return undefined
  const section = match[1] ?? 'general'
  return COMPANY.includes(section as Section) ? (section as Section) : undefined
}

/** The sections of the workspace settings, as tabs above each settings page. */
export function SettingsNav({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const { pathname } = useLocation()
  const bar = useRef<HTMLElement>(null)
  // With a dozen tabs the bar scrolls on a phone: the current one stays in view.
  useEffect(() => {
    bar.current
      ?.querySelector('[aria-current=page]')
      ?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [pathname])
  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-4 sm:px-10 sm:pt-6">
      <nav
        ref={bar}
        aria-label={t('nav.label')}
        className="flex gap-4 overflow-x-auto border-b border-border"
      >
        {settingsSections(workspace).map((section) => (
          <NavLink
            key={section}
            to={sectionPath(workspace.slug, section)}
            end={section === 'general'}
            className={navTabClasses}
          >
            {t(`nav.${section}`)}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
