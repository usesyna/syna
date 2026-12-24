import { FileText } from 'lucide-react'
import { Popover as PopoverPrimitive } from 'radix-ui'
import { useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { iconSm } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { popoverSurfaceClasses } from '@/components/ui/Popover'
import { Spinner } from '@/components/ui/Spinner'
import { isPageNode, usePageChildren } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { useDebouncedValue, useSuggestions } from '@/features/search/api'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useInsertFile } from './api'
import type { ProjectFile } from './api'
import { middleTruncate } from './grouping'

interface Choice {
  id: string
  title: string
  icon: string | null
  levelRank: number
}

/**
 * "Insert into a page": find a page of the project by its title and the file
 * goes at its end, as a block, through the page's own room. When the page is
 * read more widely than the file, it says so before: those readers will not see it.
 */
export function InsertPicker({
  project,
  file,
  anchor,
  onClose,
  onCloseAutoFocus,
}: {
  project: Project
  file: ProjectFile | null
  /** What the picker hangs from: the button, or the row the keyboard is on. */
  anchor: HTMLElement | null
  onClose: () => void
  /** Where the keyboard goes back as the picker closes: it hangs from no trigger. */
  onCloseAutoFocus?: (event: Event) => void
}) {
  const { t } = useTranslation('files')
  return (
    <PopoverPrimitive.Root
      open={Boolean(file && anchor)}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <PopoverPrimitive.Anchor virtualRef={{ current: anchor }} />
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          side="bottom"
          align="end"
          sideOffset={6}
          collisionPadding={8}
          onCloseAutoFocus={onCloseAutoFocus}
          aria-label={file ? t('library.insert.title', { name: file.name }) : undefined}
          className={cn(popoverSurfaceClasses, 'z-(--z-menu) w-86 max-w-[calc(100vw-1rem)] p-1.5')}
        >
          {file ? <Picker project={project} file={file} onClose={onClose} /> : null}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

function Picker({
  project,
  file,
  onClose,
}: {
  project: Project
  file: ProjectFile
  onClose: () => void
}) {
  const { t } = useTranslation('files')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const personal = useIsPersonal()
  const levels = useLevels(personal ? undefined : workspace.id).data ?? []
  const navigate = useNavigate()
  const toast = useToast()
  const insert = useInsertFile(project.id)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const typed = useDebouncedValue(query.trim(), 120)
  const roots = usePageChildren(project.id, null)
  // Filtered on the project by the server: pages elsewhere never crowd out the ones here.
  const found = useSuggestions({
    q: typed,
    workspaceId: workspace.id,
    projectId: project.id,
    kinds: ['page'],
    limit: 12,
  })

  // Before anything is typed: the pages at the top of the project, then what is found by title.
  const choices: Choice[] = typed
    ? (found.data ?? [])
        .filter((item) => item.project_id === project.id && item.page_id)
        .map((item) => ({
          id: item.page_id ?? '',
          title: item.title,
          icon: item.icon,
          levelRank: item.level_rank,
        }))
    : (roots.data ?? [])
        .filter(isPageNode)
        .filter((node) => node.kind === 'doc')
        .slice(0, 8)
        .map((node) => ({
          id: node.id,
          title: node.title,
          icon: node.icon,
          levelRank: node.level_rank,
        }))
  const loading = typed ? found.isFetching && !found.data : roots.isPending
  // What is listed is not yet what was typed: the debounce, or the last search still on screen.
  const settling =
    query.trim() !== typed || (typed ? found.isPlaceholderData || !found.data : roots.isPending)
  const current = choices[Math.min(active, choices.length - 1)]
  const levelOf = (rank: number) => {
    const level = levels.find((item) => item.rank === rank)
    return level ? levelName(level, tCommon) : null
  }
  const pageLevel = current ? levelOf(current.levelRank) : null
  const fileLevel = levelOf(file.level_rank)

  const pick = (choice: Choice | undefined) => {
    if (!choice || insert.isPending) return
    // The list may close while the file is on its way: the outcome is told all the same.
    insert.mutateAsync({ fileId: file.id, pageId: choice.id }).then(
      () => {
        onClose()
        toast({
          title: t('library.insert.done', { title: choice.title || t('library.untitled') }),
          description: t('library.insert.where'),
          action: {
            label: t('library.insert.open'),
            onClick: () => void navigate(pagePaths.page(workspace.slug, project.slug, choice.id)),
          },
        })
      },
      (error: unknown) => {
        const message =
          isApiError(error, 409) && error.code === 'page.not_a_document'
            ? t('library.insert.notDoc')
            : isApiError(error, 413)
              ? t('library.insert.tooLarge')
              : isApiError(error, 404)
                ? t('library.insert.notFound')
                : errorMessage(error)
        toast({ tone: 'error', title: t('library.insert.failed'), description: message })
      },
    )
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((index) => Math.max(0, Math.min(choices.length - 1, index + step)))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      // Enter picks what the person sees for what they typed, never a page of an earlier list.
      if (event.nativeEvent.isComposing || settling) return
      pick(current)
    }
  }

  return (
    <div aria-busy={insert.isPending || undefined}>
      <p className="px-2 pt-1.5 pb-1 text-xs font-semibold text-fg-subtle">
        {t('library.insert.title', { name: middleTruncate(file.name, 34) })}
      </p>
      <SearchField
        autoFocus
        value={query}
        onValueChange={(value) => {
          setQuery(value)
          setActive(0)
        }}
        onKeyDown={onKeyDown}
        label={t('library.insert.search', { project: project.name })}
        placeholder={t('library.insert.search', { project: project.name })}
        autoComplete="off"
        role="combobox"
        aria-expanded
        aria-controls="files-insert-pages"
        aria-activedescendant={current ? `files-insert-${current.id}` : undefined}
        className="m-0.5 mb-1.5"
      />
      <div id="files-insert-pages" role="listbox" aria-label={t('library.insert.pages')}>
        {choices.map((choice, index) => (
          <button
            key={choice.id}
            id={`files-insert-${choice.id}`}
            type="button"
            role="option"
            aria-selected={index === active}
            tabIndex={-1}
            onMouseEnter={() => setActive(index)}
            onClick={() => pick(choice)}
            className={cn(
              'flex min-h-(--row-height) w-full cursor-pointer items-center gap-2 rounded-md px-2 text-left text-sm',
              index === active && 'bg-glass-accent',
            )}
          >
            {choice.icon ? (
              <span aria-hidden className="grid size-3.5 place-items-center text-sm">
                {choice.icon}
              </span>
            ) : (
              <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
            )}
            <span className="min-w-0 flex-1 truncate">{choice.title || t('library.untitled')}</span>
            {!personal && choice.levelRank !== project.default_level_rank ? (
              <span className="shrink-0 text-xs text-fg-subtle">{levelOf(choice.levelRank)}</span>
            ) : null}
          </button>
        ))}
        {!choices.length ? (
          <p className="flex items-center gap-2 px-2 py-2.5 text-sm text-fg-subtle">
            {loading ? <Spinner /> : null}
            {loading
              ? t('library.insert.searching')
              : typed
                ? t('library.insert.nothing', { project: project.name })
                : t('library.insert.noPages')}
          </p>
        ) : null}
      </div>
      {!personal && current && pageLevel && fileLevel && current.levelRank < file.level_rank ? (
        <p className="mx-0.5 mt-1 rounded-md bg-warning-soft px-2.5 py-2 text-xs leading-snug text-warning-text">
          {t('library.insert.wider', {
            title: current.title || t('library.untitled'),
            page: pageLevel,
            file: fileLevel,
          })}
        </p>
      ) : null}
      <p className="mt-1.5 flex items-center gap-1.5 border-t border-glass-divider px-2 pt-1.5 pb-0.5 text-xs text-fg-subtle">
        {insert.isPending ? <Spinner /> : <Kbd>↵</Kbd>}
        {t('library.insert.atEnd')}
      </p>
    </div>
  )
}
