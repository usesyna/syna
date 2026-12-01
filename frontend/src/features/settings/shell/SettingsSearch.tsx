import { useQueries } from '@tanstack/react-query'
import { Check, Eye, Search, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { hasCapability, queryKeys, useInstance, useMe, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { IconButton } from '@/components/ui/Button'
import { veilClasses } from '@/components/ui/Dialog'
import { Kbd } from '@/components/ui/Kbd'
import { useGoogleAccount } from '@/features/google/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { recentProjects, setSettingsSearchOpen, useSettingsSearchOpen } from './memory'
import { normalise, searchIndex, searchSettings, showsProjects } from './registry'
import type { SearchEntry, SearchNames } from './registry'
import { SCOPE_DOT } from './frame'
import { SectionIcon } from './icons'

const SHOWN = 40

/** The names the search shows, in the language of the person. */
export function useSearchNames(): SearchNames {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  return {
    you: (section) => t(`shell.you.${section}`),
    workspace: (section) => t(`shell.workspace.${section}`),
    server: (section) => t(`shell.server.${section}`),
    row: (id) => t(`shell.rows.${id}` as 'shell.rows.theme'),
    project: (name) => t('shell.projectSettings', { name }),
    group: (scope) => t(`shell.groups.${scope === 'projects' ? 'projects' : scope}`),
    workspaceName: label,
  }
}

/** The projects of every workspace that lists them in Settings, fetched while `enabled`. */
export function useEveryProject(workspaces: Workspace[], enabled: boolean) {
  const listed = workspaces.filter(showsProjects)
  const results = useQueries({
    queries: listed.map((workspace) => ({
      queryKey: queryKeys.projects(workspace.id),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/workspaces/{workspace_id}/projects', {
            params: { path: { workspace_id: workspace.id } },
          }),
        ),
      enabled,
    })),
  })
  const projects: Record<string, Project[] | undefined> = {}
  listed.forEach((workspace, index) => {
    projects[workspace.id] = results[index]?.data
  })
  return projects
}

/**
 * ⌘, or / inside Settings: every setting of every workspace and project the person reaches,
 * each with its workspace, who it applies to and whether they may change it.
 */
export function SettingsSearch({ current }: { current: Workspace }) {
  const open = useSettingsSearchOpen()
  return (
    <DialogPrimitive.Root open={open} onOpenChange={setSettingsSearchOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        {open ? <SearchBody current={current} /> : null}
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

function SearchBody({ current }: { current: Workspace }) {
  const { t } = useTranslation('settings')
  const navigate = useNavigate()
  const workspaces = useWorkspaces()
  const instanceAdmin = Boolean(useMe().data?.user.is_instance_admin)
  // The same rule as the profile: offered by the server, or an account still connected.
  const googleOffered = hasCapability(useInstance().data, 'google_sign_in')
  const googleConnected = Boolean(useGoogleAccount(!googleOffered).data?.connected)
  const google = googleOffered || googleConnected
  const names = useSearchNames()
  const projects = useEveryProject(workspaces, true)
  const phone = useMediaQuery(PHONE)
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState(0)

  // A few hundred entries at most: built again on each render, as the projects arrive.
  const index = searchIndex({ workspaces, projects, instanceAdmin, google, names })
  const typed = query.trim() !== ''
  const all = typed ? searchSettings(index, query, current.id) : []
  const results = typed ? all.slice(0, SHOWN) : suggestions(index, current)
  const active = Math.min(selected, Math.max(results.length - 1, 0))

  const go = (entry: SearchEntry) => {
    setSettingsSearchOpen(false)
    void navigate(entry.href)
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setSelected(Math.min(results.length - 1, active + 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setSelected(Math.max(0, active - 1))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const entry = results[active]
      if (entry) go(entry)
    }
  }

  const spaces = new Set(all.flatMap((entry) => (entry.workspace ? [entry.workspace.id] : [])))
  const resultsText = t('shell.search.results', { count: all.length })
  const heading = !typed
    ? t('shell.search.suggested')
    : spaces.size > 1
      ? t('shell.search.inSpaces', { results: resultsText, count: spaces.size })
      : spaces.size === 1
        ? t('shell.search.inSpace', {
            results: resultsText,
            name: names.workspaceName(all.find((entry) => entry.workspace)!.workspace!),
          })
        : resultsText
  const word = normalise(query).trim().split(/\s+/)[0] ?? ''

  return (
    <DialogPrimitive.Content
      aria-describedby={undefined}
      className={cn(
        'fixed z-(--z-modal) flex flex-col overflow-hidden text-sm text-fg outline-none',
        // On a phone the search takes the whole screen, on paper; elsewhere it floats on glass.
        phone
          ? 'paper inset-0'
          : 'glass-modal top-[12vh] left-1/2 max-h-[76vh] w-160 max-w-[calc(100vw-2rem)] -translate-x-1/2 rounded-xl',
        'data-[state=open]:anim-rise data-[state=closed]:anim-exit',
      )}
    >
      <DialogPrimitive.Title className="sr-only">{t('shell.search.label')}</DialogPrimitive.Title>
      <div className="flex h-14 shrink-0 items-center gap-3 border-b border-glass-divider pr-3 pl-4.5">
        <Search aria-hidden className="text-fg-muted" />
        <input
          autoFocus
          role="combobox"
          aria-expanded
          aria-controls="settings-search-results"
          aria-activedescendant={results.length ? `settings-result-${active}` : undefined}
          aria-label={t('shell.search.label')}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value)
            setSelected(0)
          }}
          onKeyDown={onKeyDown}
          placeholder={t('shell.search.placeholder')}
          className="h-full min-w-0 flex-1 bg-transparent text-[1.0625rem] font-medium caret-secondary-text outline-none placeholder:font-regular placeholder:text-fg-subtle"
        />
        <span className="max-[760px]:hidden">
          <Kbd>esc</Kbd>
        </span>
        <DialogPrimitive.Close asChild>
          <IconButton
            label={t('shell.search.close')}
            icon={<X aria-hidden />}
            variant="ghost"
            className="min-[761px]:hidden"
          />
        </DialogPrimitive.Close>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pt-1.5 pb-2">
        <p className="px-2 pt-2 pb-1 text-xs font-semibold text-fg-subtle">{heading}</p>
        {typed && !results.length ? (
          <p className="px-3 py-4 text-fg-muted">
            {t('shell.search.empty', { query: query.trim() })}
          </p>
        ) : (
          <div id="settings-search-results" role="listbox" aria-label={heading}>
            {results.map((entry, position) => (
              <Result
                key={entry.key}
                id={`settings-result-${position}`}
                entry={entry}
                word={word}
                selected={position === active}
                onHover={() => setSelected(position)}
                onSelect={() => go(entry)}
              />
            ))}
          </div>
        )}
        {!typed ? (
          <p className="px-2.5 pt-2 pb-1 text-xs text-fg-subtle">
            {t('shell.search.hint', { count: workspaces.length })}
          </p>
        ) : all.length > results.length ? (
          <p className="px-2.5 pt-2 pb-1 text-xs text-fg-subtle">
            {t('shell.search.more', { shown: results.length, total: all.length })}
          </p>
        ) : null}
      </div>
      <div className="flex h-9.5 shrink-0 items-center gap-4 border-t border-glass-divider bg-glass-hover px-4 text-xs text-fg-subtle max-[760px]:hidden">
        <span className="inline-flex items-center gap-1.5">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd>
          {t('shell.search.move')}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Kbd>↵</Kbd>
          {t('shell.search.open')}
        </span>
        <span className="ml-auto">{t('shell.search.dot')}</span>
      </div>
    </DialogPrimitive.Content>
  )
}

/** What the search offers before anything is typed: the settings people look for most. */
function suggestions(index: SearchEntry[], current: Workspace): SearchEntry[] {
  const find = (test: (entry: SearchEntry) => boolean) => index.find(test)
  const recent = recentProjects(current.slug)[0]
  return [
    find((entry) => entry.key.endsWith('/you/appearance#theme')),
    find((entry) => entry.page && entry.workspace?.id === current.id && entry.section === 'levels'),
    find((entry) => entry.workspace?.id === current.id && entry.key.endsWith('/people#invite')),
    find(
      (entry) =>
        entry.page &&
        entry.workspace?.id === current.id &&
        Boolean(entry.project) &&
        (!recent || entry.project!.slug === recent),
    ),
    find((entry) => entry.key.endsWith('/you/notifications#email')),
    find((entry) => entry.key.endsWith('/server/appearance#palette')),
  ].filter((entry): entry is SearchEntry => Boolean(entry))
}

function Highlight({ text, word }: { text: string; word: string }) {
  const at = word ? normalise(text).indexOf(word) : -1
  if (at < 0) return <>{text}</>
  return (
    <>
      {text.slice(0, at)}
      <mark className="bg-transparent font-bold text-inherit">
        {text.slice(at, at + word.length)}
      </mark>
      {text.slice(at + word.length)}
    </>
  )
}

function Result({
  id,
  entry,
  word,
  selected,
  onHover,
  onSelect,
}: {
  id: string
  entry: SearchEntry
  word: string
  selected: boolean
  onHover: () => void
  onSelect: () => void
}) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()
  let lead: ReactNode
  if (entry.project) {
    lead = (
      <Avatar
        name={entry.project.name}
        icon={entry.project.icon}
        size="sm"
        shape="square"
        decorative
      />
    )
  } else {
    lead = <SectionIcon scope={entry.scope} section={entry.section} />
  }
  const perm = entry.editable
    ? t('shell.perm.yes')
    : entry.scope === 'workspace'
      ? t('shell.perm.workspace', { name: label(entry.workspace!) })
      : entry.scope === 'project'
        ? t('shell.perm.project')
        : t('shell.perm.server')
  return (
    <div
      id={id}
      role="option"
      aria-selected={selected}
      onMouseMove={onHover}
      onClick={onSelect}
      className={cn(
        'grid cursor-pointer grid-cols-[20px_minmax(0,1fr)_auto] items-center max-[760px]:grid-cols-[20px_minmax(0,1fr)] gap-x-3 gap-y-0.5 rounded-md px-2.5 py-2',
        'hover:bg-glass-hover [&>svg]:self-start [&>svg]:text-fg-subtle',
        selected &&
          'bg-glass-accent shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_16%,transparent)]',
      )}
    >
      <span className="mt-0.5 self-start text-fg-subtle">{lead}</span>
      <div className="min-w-0">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 font-semibold">
          <span className="min-w-0">
            <Highlight text={entry.label} word={word} />
          </span>
          {entry.workspace ? (
            <span className="inline-flex max-w-full items-center gap-1 rounded-xs bg-glass-hover px-1.5 py-0.5 text-xs font-medium text-fg-muted">
              <Avatar
                name={label(entry.workspace)}
                icon={entry.workspace.icon}
                size="xs"
                shape="square"
                decorative
              />
              <span className="truncate">{label(entry.workspace)}</span>
            </span>
          ) : null}
        </div>
        <div className="truncate text-xs text-fg-subtle">{entry.path}</div>
      </div>
      <div className="grid justify-items-end gap-0.5 max-[760px]:col-start-2 max-[760px]:flex max-[760px]:flex-wrap max-[760px]:gap-x-3">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold whitespace-nowrap text-fg-muted">
          <span aria-hidden className={cn('size-1.75 rounded-full', SCOPE_DOT[entry.scope])} />
          {t(`shell.tags.${entry.scope}`)}
        </span>
        <span
          className={cn(
            'inline-flex items-center gap-1 text-xs whitespace-nowrap',
            entry.editable ? 'text-success-text' : 'text-fg-subtle',
          )}
        >
          {entry.editable ? (
            <Check aria-hidden className="size-3" />
          ) : (
            <Eye aria-hidden className="size-3" />
          )}
          {perm}
        </span>
      </div>
    </div>
  )
}
