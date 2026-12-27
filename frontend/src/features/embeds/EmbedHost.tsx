import { useBlockNoteEditor } from '@blocknote/react'
import { useQueries, useQueryClient } from '@tanstack/react-query'
import { ChartColumn, ChevronLeft, Hash, Plus, Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { databaseKeys, useDatabase, useWorkspaceDatabases } from '@/features/databases/api'
import { DEFAULT_CHART } from '@/features/databases/model/types'
import { initialConfig, LAYOUT_ICONS } from '@/features/databases/view/layouts'
import { invalidatePages, useCreatePage, usePage } from '@/features/pages/api'
import type { PageEditor } from '@/features/pages/editor/schema'
import { PageIcon } from '@/features/pages/PageIcon'
import { useCreateWhiteboard, whiteboardKeys } from '@/features/whiteboards/api'
import type { Whiteboard } from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { ownViewName } from './embedState'
import { useHost } from './parts'
import { openBoard, requestEmbed, useEmbedRequest } from './state'

type AnyBlock = PageEditor['document'][number]
type NewBlock = Parameters<PageEditor['insertBlocks']>[0][number]

function isEmptyParagraph(block: AnyBlock | undefined): boolean {
  return (
    block?.type === 'paragraph' &&
    Array.isArray(block.content) &&
    block.content.length === 0 &&
    block.children.length === 0
  )
}

/** Puts the block where the slash menu was opened: in place of an empty line, else after it. */
export function place(editor: PageEditor, anchorId: string, block: NewBlock): string | null {
  const anchor = editor.getBlock(anchorId)
  const last = editor.document[editor.document.length - 1]
  if (!anchor && !last) return null
  // A place of a dashboard that waits for its view takes it.
  if (anchor?.type === 'databaseView' && !anchor.props.databaseId) {
    return editor.updateBlock(anchor, block).id
  }
  // The empty line turns into the block, as the editor's own "/" entries do. Replacing it would
  // let the editor tidy the layout around it: a column list whose other columns are still
  // empty would dissolve.
  if (anchor && isEmptyParagraph(anchor)) return editor.updateBlock(anchor, block).id
  return editor.insertBlocks([block], anchor ?? last!, 'after')[0]?.id ?? null
}

/**
 * Does what the slash menu asked for an embed: makes a whiteboard or a
 * database under the page and inserts its block, or opens a picker.
 */
export function EmbedHost() {
  const { t } = useTranslation('embeds')
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const host = useHost()
  const queryClient = useQueryClient()
  const notify = useToast()
  const asked = useEmbedRequest()
  const request = asked && asked.hostId === host.references?.pageId ? asked : null
  const page = usePage(host.references?.pageId)
  const createBoard = useCreateWhiteboard()
  const createPage = useCreatePage(page.data?.project_id ?? '')
  const handled = useRef<typeof request>(null)

  useEffect(() => {
    if (!request || handled.current === request) return
    if (
      request.kind !== 'newWhiteboard' &&
      request.kind !== 'newDatabase' &&
      request.kind !== 'newHtml'
    )
      return
    handled.current = request
    requestEmbed(null)
    const pageData = page.data
    if (!pageData) return
    const { anchorId } = request
    if (request.kind === 'newHtml') {
      createPage.mutate(
        { title: '', kind: 'html', parent_id: pageData.id },
        {
          onSuccess: (page) =>
            place(editor, anchorId, { type: 'htmlPage', props: { htmlPageId: page.id } }),
          onError: (error) =>
            notify({
              tone: 'error',
              title: t('html.createFailed'),
              description: errorMessage(error),
            }),
        },
      )
      return
    }
    if (request.kind === 'newWhiteboard') {
      createBoard.mutate(
        { projectId: pageData.project_id, parentPageId: pageData.id },
        {
          onSuccess: (board) => {
            const blockId = place(editor, anchorId, {
              type: 'whiteboard',
              props: { whiteboardId: board.id },
            })
            if (blockId) openBoard({ hostId: pageData.id, whiteboardId: board.id, blockId })
          },
          onError: (error) =>
            notify({
              tone: 'error',
              title: t('whiteboard.createFailed'),
              description: errorMessage(error),
            }),
        },
      )
      return
    }
    unwrap(
      api.POST('/api/v1/projects/{project_id}/databases', {
        params: { path: { project_id: pageData.project_id } },
        body: { title: '', parent_id: pageData.id },
      }),
    ).then(
      (database) => {
        queryClient.setQueryData(databaseKeys.detail(database.id), database)
        void invalidatePages(queryClient)
        place(editor, anchorId, {
          type: 'databaseView',
          props: { databaseId: database.id, viewId: database.views[0]?.id ?? '' },
        })
      },
      (error: unknown) =>
        notify({
          tone: 'error',
          title: t('database.createFailed'),
          description: errorMessage(error),
        }),
    )
  }, [request, page.data, editor, createBoard, createPage, queryClient, notify, t])

  const picking =
    request?.kind === 'pickWhiteboard' ||
    request?.kind === 'pickDatabase' ||
    request?.kind === 'pickHtml'
      ? request
      : null
  if (!picking) return null
  const close = () => requestEmbed(null)
  if (picking.kind === 'pickHtml') {
    return (
      <HtmlPagePicker
        onClose={close}
        onPick={(htmlPageId) => {
          close()
          place(editor, picking.anchorId, { type: 'htmlPage', props: { htmlPageId } })
        }}
      />
    )
  }
  return picking.kind === 'pickWhiteboard' ? (
    <WhiteboardPicker
      onClose={close}
      onPick={(board) => {
        close()
        place(editor, picking.anchorId, { type: 'whiteboard', props: { whiteboardId: board.id } })
      }}
    />
  ) : (
    <DatabasePicker
      onClose={close}
      onPick={(databaseId, viewId) => {
        close()
        place(editor, picking.anchorId, { type: 'databaseView', props: { databaseId, viewId } })
      }}
    />
  )
}

/** The dialog every picker of targets uses: a title, a lead, a search field and the choices. */
export function PickerDialog({
  title,
  lead,
  query,
  onQuery,
  onClose,
  children,
}: {
  title: string
  lead: string
  query: string
  onQuery: (query: string) => void
  onClose: () => void
  children: ReactNode
}) {
  const { t } = useTranslation('embeds')
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[min(36rem,calc(var(--screen)-2rem))] w-120 flex-col">
        <DialogHeader title={title} />
        <DialogBody className="flex min-h-0 flex-col gap-3">
          <DialogDescription>{lead}</DialogDescription>
          <label className="flex h-9 items-center gap-2 rounded-md border border-border-control bg-surface px-2.5 focus-within:border-focus">
            <Search aria-hidden className="size-4 text-fg-subtle" />
            <input
              autoFocus
              value={query}
              onChange={(event) => onQuery(event.target.value)}
              placeholder={t('picker.search')}
              aria-label={t('picker.search')}
              className="min-w-0 flex-1 bg-transparent text-md outline-none placeholder:text-fg-disabled"
            />
          </label>
          <div className="-mx-2 min-h-0 flex-1 overflow-y-auto px-2 pb-1">{children}</div>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}

/** One target to pick, in a picker. */
export function Choice({
  icon,
  label,
  hint,
  onSelect,
}: {
  icon: ReactNode
  label: string
  hint?: string
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className="flex w-full cursor-pointer items-center gap-2.5 rounded-sm px-2 py-1.5 text-left text-md text-fg hover:bg-glass-hover focus-visible:bg-glass-hover focus-visible:outline-none [&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-fg-subtle"
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {hint ? <span className="shrink-0 text-xs text-fg-subtle">{hint}</span> : null}
    </button>
  )
}

export const matches = (title: string, query: string) =>
  title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())

function HtmlPagePicker({
  onClose,
  onPick,
}: {
  onClose: () => void
  onPick: (id: string) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tPages } = useTranslation('pages')
  const host = useHost()
  const projects = useProjects(host.workspace?.id)
  const [query, setQuery] = useState('')
  const lists = useQueries({
    queries: (projects.data ?? []).map((project) => ({
      queryKey: ['pages', 'html-list', project.id] as const,
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        unwrap(
          api.GET('/api/v1/projects/{project_id}/html-pages', {
            params: { path: { project_id: project.id } },
            signal,
          }),
        ),
    })),
  })
  const choices = (projects.data ?? []).flatMap((project, index) =>
    (lists[index]?.isError ? [] : (lists[index]?.data ?? []))
      .filter((page) => matches(page.title || tPages('untitled'), query))
      .map((page) => ({ ...page, project: project.name })),
  )
  return (
    <PickerDialog
      title={t('picker.htmlTitle')}
      lead={t('picker.htmlLead')}
      query={query}
      onQuery={setQuery}
      onClose={onClose}
    >
      {projects.isPending || lists.some((list) => list.isPending) ? (
        <Skeleton className="h-24" />
      ) : choices.length ? (
        choices.map((page) => (
          <Choice
            key={page.id}
            icon={<PageIcon kind="html" icon={page.icon} />}
            label={page.title || tPages('untitled')}
            hint={page.project}
            onSelect={() => onPick(page.id)}
          />
        ))
      ) : (
        <p className="px-2 py-6 text-center text-sm text-fg-subtle">
          {query ? t('picker.noMatch') : t('picker.noHtml')}
        </p>
      )}
    </PickerDialog>
  )
}

/** The whiteboards this person can open, in every project of the workspace. */
function WhiteboardPicker({
  onClose,
  onPick,
}: {
  onClose: () => void
  onPick: (board: Whiteboard) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tBoards } = useTranslation('whiteboards')
  const host = useHost()
  const projects = useProjects(host.workspace?.id)
  const [query, setQuery] = useState('')
  const lists = useQueries({
    queries: (projects.data ?? []).map((project: Project) => ({
      queryKey: whiteboardKeys.list(project.id),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/projects/{project_id}/whiteboards', {
            params: { path: { project_id: project.id } },
          }),
        ),
      staleTime: 30_000,
    })),
  })
  const loading = projects.isPending || lists.some((list) => list.isPending)
  const groups = (projects.data ?? [])
    .map((project, index) => ({
      project,
      boards: (lists[index]?.data ?? []).filter((board) =>
        matches(board.title || tBoards('untitled'), query),
      ),
    }))
    .filter((group) => group.boards.length > 0)

  return (
    <PickerDialog
      title={t('picker.whiteboardTitle')}
      lead={t('picker.whiteboardLead')}
      query={query}
      onQuery={setQuery}
      onClose={onClose}
    >
      {loading ? (
        <Skeleton className="h-24" />
      ) : groups.length === 0 ? (
        <p className="px-2 py-6 text-center text-sm text-fg-subtle">
          {query ? t('picker.noMatch') : t('picker.noWhiteboards')}
        </p>
      ) : (
        groups.map(({ project, boards }) => (
          <section key={project.id} aria-label={project.name} className="mb-2">
            <h3 className="px-2 pt-1 pb-0.5 text-xs font-semibold text-fg-subtle">
              {project.name}
            </h3>
            {boards.map((board) => (
              <Choice
                key={board.id}
                icon={<BoardIcon icon={board.icon} />}
                label={board.title || tBoards('untitled')}
                onSelect={() => onPick(board)}
              />
            ))}
          </section>
        ))
      )}
    </PickerDialog>
  )
}

/** A database this person can read, then one of its views or a new one for this page. */
function DatabasePicker({
  onClose,
  onPick,
}: {
  onClose: () => void
  onPick: (databaseId: string, viewId: string) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tDb } = useTranslation('databases')
  const host = useHost()
  const notify = useToast()
  const queryClient = useQueryClient()
  const databases = useWorkspaceDatabases(host.workspace?.id ?? '', Boolean(host.workspace))
  const projects = useProjects(host.workspace?.id)
  const [query, setQuery] = useState('')
  const [chosen, setChosen] = useState<string | null>(null)
  const database = useDatabase(chosen ?? undefined)
  const [creating, setCreating] = useState(false)

  const pageId = host.references?.pageId
  if (chosen) {
    const views = database.data?.views ?? []
    // The new view belongs to the page: it stays out of the database's own views.
    const newView = async (kind: 'table' | 'chart' | 'number') => {
      if (!database.data || !pageId) return
      setCreating(true)
      try {
        const view = await unwrap(
          api.POST('/api/v1/databases/{database_id}/views', {
            params: { path: { database_id: database.data.id } },
            body: {
              name: ownViewName(
                database.data.title,
                kind === 'number' ? t('picker.number') : tDb(`layouts.${kind}`),
              ),
              layout: kind === 'table' ? 'table' : 'chart',
              config: (kind === 'number'
                ? { chart: { ...DEFAULT_CHART, type: 'number' } }
                : initialConfig(kind, database.data)) as Record<string, unknown>,
              page_id: pageId,
            },
          }),
        )
        queryClient.setQueryData(databaseKeys.blockView(view.id), view)
        onPick(database.data.id, view.id)
      } catch (error) {
        notify({
          tone: 'error',
          title: t('picker.newViewFailed'),
          description: errorMessage(error),
        })
      } finally {
        setCreating(false)
      }
    }
    return (
      <PickerDialog
        title={database.data?.title || tDb('untitled')}
        lead={t('picker.viewLead')}
        query={query}
        onQuery={setQuery}
        onClose={onClose}
      >
        <Button size="sm" variant="ghost" className="mb-1" onClick={() => setChosen(null)}>
          <ChevronLeft aria-hidden className="size-3.5" />
          {t('picker.back')}
        </Button>
        {database.isPending ? (
          <Skeleton className="h-16" />
        ) : (
          <>
            {views
              .filter((view) => matches(view.name, query))
              .map((view) => {
                const Icon = LAYOUT_ICONS[view.layout]
                return (
                  <Choice
                    key={view.id}
                    icon={<Icon aria-hidden />}
                    label={view.name}
                    hint={tDb(`layouts.${view.layout}`)}
                    onSelect={() => onPick(chosen, view.id)}
                  />
                )
              })}
            {database.data && pageId ? (
              <div
                className={cn('mt-1 border-t border-glass-divider pt-1', creating && 'opacity-60')}
              >
                <Choice
                  icon={<Plus aria-hidden />}
                  label={t('picker.newView')}
                  onSelect={() => void newView('table')}
                />
                <Choice
                  icon={<ChartColumn aria-hidden />}
                  label={t('picker.newChart')}
                  onSelect={() => void newView('chart')}
                />
                <Choice
                  icon={<Hash aria-hidden />}
                  label={t('picker.newNumber')}
                  onSelect={() => void newView('number')}
                />
              </div>
            ) : null}
          </>
        )}
      </PickerDialog>
    )
  }

  const list = (databases.data ?? []).filter((item) =>
    matches(item.title || tDb('untitled'), query),
  )
  const projectName = (id: string) => projects.data?.find((project) => project.id === id)?.name
  return (
    <PickerDialog
      title={t('picker.databaseTitle')}
      lead={t('picker.databaseLead')}
      query={query}
      onQuery={setQuery}
      onClose={onClose}
    >
      {databases.isPending ? (
        <Skeleton className="h-24" />
      ) : list.length === 0 ? (
        <p className="px-2 py-6 text-center text-sm text-fg-subtle">
          {query ? t('picker.noMatch') : t('picker.noDatabases')}
        </p>
      ) : (
        list.map((item) => (
          <Choice
            key={item.id}
            icon={<PageIcon kind="database" icon={item.icon} />}
            label={item.title || tDb('untitled')}
            hint={projectName(item.project_id)}
            onSelect={() => {
              setQuery('')
              setChosen(item.id)
            }}
          />
        ))
      )}
    </PickerDialog>
  )
}
