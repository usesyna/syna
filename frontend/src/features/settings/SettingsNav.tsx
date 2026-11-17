import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { cn } from '@/lib/cn'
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
  'activity',
]
// A personal workspace has no roles or levels to manage; its pages can still be published.
const PERSONAL: Section[] = ['general', 'models', 'sharing']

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

const tabClasses = cn(
  'relative inline-flex h-9 shrink-0 items-center text-sm font-medium whitespace-nowrap text-fg-subtle hover:text-fg',
  'aria-[current=page]:font-semibold aria-[current=page]:text-fg',
  'aria-[current=page]:after:absolute aria-[current=page]:after:inset-x-0 aria-[current=page]:after:-bottom-px aria-[current=page]:after:h-0.5 aria-[current=page]:after:bg-fg',
)

/** The sections of the workspace settings, as tabs above each settings page. */
export function SettingsNav({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-4 sm:px-10 sm:pt-6">
      <nav
        aria-label={t('nav.label')}
        className="flex gap-5 overflow-x-auto border-b border-border"
      >
        {settingsSections(workspace).map((section) => (
          <NavLink
            key={section}
            to={sectionPath(workspace.slug, section)}
            end={section === 'general'}
            className={tabClasses}
          >
            {t(`nav.${section}`)}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
