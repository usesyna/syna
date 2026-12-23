import { useTranslation } from 'react-i18next'
import { useEffect, useRef, useState } from 'react'
import { NavLink, useLocation } from 'react-router'
import { hasCapability, isAdminRole, useInstance } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { navTabClasses } from '@/components/ui/Tabs'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import type { SettingsSection } from '@/lib/paths'

type Section = 'general' | 'agents' | SettingsSection

const COMPANY: Section[] = [
  'general',
  'people',
  'access',
  'levels',
  'models',
  'agents',
  'sharing',
  'data',
  'calls',
  'emoji',
  'groups',
  'bots',
  'activity',
]
// A personal workspace has no roles or levels to manage; its pages can still be published.
const PERSONAL: Section[] = ['general', 'models', 'agents', 'sharing', 'data']
// What every member of a company workspace may open; the rest is for owners and admins.
const MEMBER: Section[] = ['people', 'agents']

/**
 * The sections this person may open, in order: everything for the owners and admins,
 * the people of the workspace and connecting an agent for every other member, nothing
 * for a guest. "Connect an agent" only while the instance runs its agent server.
 */
export function settingsSections(
  workspace: Pick<Workspace, 'kind' | 'role'>,
  agents: boolean,
): Section[] {
  const all = workspace.kind === 'personal' ? PERSONAL : COMPANY
  const allowed = isAdminRole(workspace.role)
    ? all
    : workspace.role === 'guest'
      ? []
      : all.filter((section) => MEMBER.includes(section))
  return allowed.filter((section) => agents || section !== 'agents')
}

/** The sections of the settings this person may open in the current workspace. */
export function useSettingsSections(workspace: Workspace): Section[] {
  return settingsSections(workspace, hasCapability(useInstance().data, 'mcp'))
}

export function sectionPath(workspace: string, section: Section): string {
  if (section === 'general') return paths.settings(workspace)
  if (section === 'agents') return paths.connectAgent(workspace)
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
  const { t, i18n } = useTranslation('settings')
  const { pathname } = useLocation()
  const bar = useRef<HTMLElement>(null)
  const sections = useSettingsSections(workspace)
  const [more, setMore] = useState(false)
  // With a dozen tabs the bar scrolls: the current one stays in view, also when the tabs
  // change width (the language) or number (sections known once the instance answers).
  useEffect(() => {
    bar.current
      ?.querySelector('[aria-current=page]')
      ?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [pathname, i18n.language, sections.length])
  // While tabs hide past the right edge, the edge fades to say so.
  useEffect(() => {
    const element = bar.current
    if (!element) return
    const measure = () =>
      setMore(element.scrollLeft + element.clientWidth < element.scrollWidth - 1)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    element.addEventListener('scroll', measure, { passive: true })
    return () => {
      observer.disconnect()
      element.removeEventListener('scroll', measure)
    }
  }, [sections.length])
  return (
    <div className="mx-auto w-full max-w-200 px-5 pt-4 sm:px-10 sm:pt-6">
      <nav
        ref={bar}
        aria-label={t('nav.label')}
        className={cn(
          'flex scroll-px-6 gap-4 overflow-x-auto border-b border-border [scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
          more && '[mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]',
        )}
      >
        {sections.map((section) => (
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
