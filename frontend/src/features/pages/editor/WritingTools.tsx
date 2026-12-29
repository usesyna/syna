import { GenericPopover, useComponentsContext } from '@blocknote/react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  CheckSquare,
  FileText,
  Flag,
  Languages,
  List,
  Lock,
  MessageCircle,
  Pencil,
  RotateCcw,
  Search,
  Sparkles,
  SpellCheck,
  Table2,
} from 'lucide-react'
import { createContext, useContext, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { WebsocketProvider } from 'y-websocket'
import type { Schemas } from '@/api/client'
import { useLevels } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Button, IconButton } from '@/components/ui/Button'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { pageKeys } from '../api'
import { PageQuestionCard } from './PageQuestionCard'
import { sendAnswerInsertion, sendWritingEdit } from './realtimeSession'
import type { PageBlock, PageEditor } from './schema'
import { isolateUndo } from './undo'
import {
  checkWriting,
  proposeWriting,
  writingAvailability,
  writingError,
  writingPageContent,
} from './writingApi'
import type { WritingError } from './writingApi'
import { checkedProposal, proposalBlocks, proposalUpdate, writingSnapshot } from './writingEditor'
import type { WritingAction, WritingSnapshot } from './writingEditor'

const WritingControls = createContext<{
  enabled: boolean
  noModel: boolean
  editable: boolean
  workspaceSlug: string
  open: (question?: boolean) => void
} | null>(null)

export function useWritingControls() {
  return useContext(WritingControls)
}

export function WritingToolbarButton() {
  const { t } = useTranslation('pages')
  const controls = useWritingControls()
  const components = useComponentsContext()!
  if (!controls?.enabled || !controls.editable) return null
  return (
    <components.FormattingToolbar.Button
      className="bn-button"
      label={t('writing.title')}
      mainTooltip={t('writing.title')}
      secondaryTooltip={`${modKeyLabel()}J`}
      icon={<Sparkles aria-hidden />}
      onClick={() => controls.open()}
    >
      {t('writing.title')}
    </components.FormattingToolbar.Button>
  )
}

interface Props {
  editor: PageEditor
  provider: WebsocketProvider
  pageId: string
  workspaceId: string
  workspaceSlug: string
  levelRank: number
  editable: boolean
  active: boolean
  language: 'en' | 'it'
  children: ReactNode
}

type WritingPanel = {
  snapshot: WritingSnapshot
  action?: WritingAction
  /** What the person asked for in their own words, with the action `custom`. */
  request?: string
  result?: Schemas['RewriteProposal']
  busy?: boolean
  error?: WritingError | 'noText'
}

export function WritingTools({
  editor,
  provider,
  pageId,
  workspaceId,
  workspaceSlug,
  levelRank,
  editable,
  active,
  language,
  children,
}: Props) {
  const { t } = useTranslation('pages')
  const { t: common } = useTranslation()
  const notify = useToast()
  const client = useQueryClient()
  const levels = useLevels(workspaceId).data ?? []
  const availability = useQuery({
    queryKey: [...pageKeys.page(pageId), 'writing', levelRank],
    queryFn: () => writingAvailability(pageId),
    enabled: active,
    staleTime: 30_000,
  })
  const slot = availability.data?.slot
  const enabled = active && Boolean(slot)
  const noModel = active && availability.data?.slot === null
  const pageLevel = levels.find((level) => level.rank === levelRank)
  const ceiling = levels.find((level) => level.rank === availability.data?.ceiling_rank)
  const blocked = availability.data?.blocked
    ? pageLevel && ceiling
      ? t('writing.ceilingWithLevels', {
          page: levelName(pageLevel, common),
          ceiling: levelName(ceiling, common),
        })
      : t('writing.ceiling')
    : null
  const [panel, setPanel] = useState<WritingPanel | null>(null)
  const [asking, setAsking] = useState(false)
  const revision = useRef(0)

  function dismiss() {
    revision.current += 1
    setPanel(null)
  }

  function open(question = false) {
    if (!active || (!question && !editable)) return
    if (!enabled) {
      if (noModel) {
        notify({ title: t('writing.modelRequired') })
        void availability.refetch()
      }
      return
    }
    dismiss()
    if (question) setAsking(true)
    else {
      setAsking(false)
      setPanel({ snapshot: writingSnapshot(editor) })
    }
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        !(event.metaKey || event.ctrlKey) ||
        event.altKey ||
        event.key.toLowerCase() !== 'j'
      )
        return
      const view = editor.prosemirrorView
      const focus = document.activeElement
      if (!view || (focus !== document.body && !view.dom.contains(focus))) return
      if (!active || (!event.shiftKey && !editable)) return
      event.preventDefault()
      event.stopPropagation()
      open(event.shiftKey)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  })

  async function run(action: WritingAction, wish?: string) {
    if (!panel || panel.busy || blocked) return
    const snapshot = panel.error === 'changed' ? writingSnapshot(editor) : panel.snapshot
    if (!snapshot.text || snapshot.text.length > 48_000) {
      setPanel({ snapshot, error: snapshot.text ? 'tooLong' : 'noText' })
      return
    }
    const request = ++revision.current
    const asked = { snapshot, action, request: wish }
    setPanel({ ...asked, busy: true })
    try {
      const { version } = await writingPageContent(pageId)
      if (!editor.prosemirrorState.doc.eq(snapshot.doc)) {
        if (request === revision.current) setPanel({ ...asked, error: 'changed' })
        return
      }
      const result = await proposeWriting(pageId, {
        action,
        request: wish,
        version,
        selection: snapshot.whole ? null : [snapshot.selection.from, snapshot.selection.to],
      })
      if (request !== revision.current) return
      if (result.replace) checkedProposal(editor, result.replace)
      checkedProposal(editor, result.insert)
      setPanel({ ...asked, result })
    } catch (cause) {
      if (request === revision.current) setPanel({ ...asked, error: writingError(cause) })
    }
  }

  const blocks =
    panel?.action && panel.result ? proposalBlocks(panel.action, panel.result.text) : []

  async function confirm(replace: boolean) {
    if (!panel?.result || panel.busy || !editable || !editor.isEditable || !blocks.length) return
    const request = ++revision.current
    setPanel({ ...panel, busy: true, error: undefined })
    const failed = (error: WritingError) => setPanel({ ...panel, busy: false, error })
    try {
      await checkWriting(pageId, panel.result.context)
      if (request !== revision.current || !editor.isEditable) return
      if (!editor.prosemirrorState.doc.eq(panel.snapshot.doc)) return failed('changed')
      const { result } = panel
      const plan = replace ? result.replace : result.insert
      if (!plan) return failed('changed')
      const update = proposalUpdate(editor, provider.doc, plan)
      const error = await sendWritingEdit(provider, result.proposal, update, (edit, origin) =>
        isolateUndo(editor, edit, origin),
      )
      if (request !== revision.current) return
      if (error) return failed(error)
      void client.invalidateQueries({ queryKey: pageKeys.revisions(pageId), refetchType: 'none' })
      dismiss()
      editor.focus()
    } catch (cause) {
      if (request === revision.current) failed(writingError(cause))
    }
  }

  const view = editor.prosemirrorView
  const atBlock =
    panel?.result && panel.snapshot.after
      ? view?.dom.querySelector(`[data-id="${CSS.escape(panel.snapshot.after.id)}"]`)
      : null
  const reference =
    panel && view
      ? {
          element: atBlock ?? view.dom,
          getBoundingClientRect: () => {
            if (atBlock) return atBlock.getBoundingClientRect()
            if (panel.snapshot.doc.eq(view.state.doc)) {
              const { left, top, bottom } = view.coordsAtPos(panel.snapshot.anchor)
              return new DOMRect(left, top, 0, bottom - top)
            }
            return view.dom.getBoundingClientRect()
          },
        }
      : null

  return (
    <WritingControls.Provider value={{ enabled, noModel, editable, workspaceSlug, open }}>
      {children}
      {active && editable && panel && reference ? (
        <GenericPopover
          reference={reference}
          focusManagerProps={{ modal: false, returnFocus: false }}
          elementProps={{ className: 'z-(--z-float)' }}
          useFloatingOptions={{
            open: true,
            placement: 'bottom-start',
            strategy: 'fixed',
            onOpenChange: (next, _, reason) => {
              if (next) return
              dismiss()
              if (reason === 'escape-key') editor.focus()
            },
          }}
        >
          {blocked ? (
            <div
              className="glass w-80 max-w-[calc(100vw-var(--space-6))] rounded-lg p-3 text-sm"
              role="status"
            >
              <h2 className="flex items-center gap-2 font-semibold">
                <Lock aria-hidden className="size-4" />
                {t('writing.blocked')}
              </h2>
              <p className="mt-1 text-fg-muted">{blocked}</p>
            </div>
          ) : panel.action ? (
            <section
              aria-label={t('writing.preview')}
              className="glass max-h-[55dvh] w-112 max-w-[calc(100vw-var(--space-6))] overflow-auto rounded-lg p-3"
            >
              <header className="flex items-center gap-2 text-xs font-semibold text-fg-muted">
                <Sparkles aria-hidden className="size-4 text-secondary-text" />
                <span className="min-w-0 truncate">
                  {panel.request ?? t(`writing.actions.${panel.action}`)}
                </span>
                <span className="ml-auto shrink-0">{t('writing.preview')}</span>
              </header>
              {panel.result ? <ProposalPreview blocks={blocks} /> : null}
              {panel.busy && !panel.result ? (
                <p role="status" className="mt-2 text-sm text-fg-muted">
                  {t('writing.working')}
                </p>
              ) : null}
              {panel.error ? (
                <p role="alert" className="mt-2 text-sm text-danger-text">
                  {t(`writing.${panel.error}`)}
                </p>
              ) : null}
              <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-border pt-2">
                {panel.result ? (
                  <>
                    {panel.result.replace && panel.action !== 'continue' ? (
                      <Button
                        size="xs"
                        variant="primary"
                        disabled={panel.busy}
                        onClick={() => void confirm(true)}
                      >
                        {t('writing.replace')}
                      </Button>
                    ) : null}
                    <Button
                      size="xs"
                      variant={
                        !panel.result.replace || panel.action === 'continue'
                          ? 'primary'
                          : 'secondary'
                      }
                      disabled={panel.busy}
                      onClick={() => void confirm(false)}
                    >
                      {t('writing.below')}
                    </Button>
                  </>
                ) : null}
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => {
                    dismiss()
                    editor.focus()
                  }}
                >
                  {t('writing.discard')}
                </Button>
                <IconButton
                  size="xs"
                  label={t('writing.retry')}
                  icon={<RotateCcw aria-hidden className="size-4" />}
                  disabled={panel.busy}
                  onClick={() => void run(panel.action!, panel.request)}
                />
              </div>
            </section>
          ) : (
            <Actions
              whole={panel.snapshot.whole}
              slot={slot}
              error={panel.error}
              onAction={run}
              onAsk={() => open(true)}
            />
          )}
        </GenericPopover>
      ) : null}
      {active && asking ? (
        <PageQuestionCard
          editor={editor}
          pageId={pageId}
          workspaceSlug={workspaceSlug}
          language={language}
          editable={editable}
          levels={levels}
          blocked={blocked}
          close={() => {
            setAsking(false)
            editor.focus()
          }}
          apply={async (proposal, anchor) => {
            const error = await sendAnswerInsertion(provider, proposal, anchor, (edit, origin) =>
              isolateUndo(editor, edit, origin),
            )
            if (error) return error
            void client.invalidateQueries({
              queryKey: pageKeys.revisions(pageId),
              refetchType: 'none',
            })
          }}
        />
      ) : null}
    </WritingControls.Provider>
  )
}

const first = [
  ['summarise', FileText],
  ['continue', ArrowRight],
  ['correct', SpellCheck],
] as const
const transforms = [
  ['list', List],
  ['table', Table2],
  ['checklist', CheckSquare],
  ['actions', Flag],
] as const
const rewrites = ['shorter', 'longer', 'clearer', 'formal', 'friendly', 'direct'] as const
const languages = ['english', 'italian', 'french', 'german', 'spanish', 'portuguese'] as const
const actionList = [
  ...first.map(([action]) => action),
  ...rewrites,
  ...languages,
  ...transforms.map(([action]) => action),
]

function Actions({
  whole,
  slot,
  error,
  onAction,
  onAsk,
}: {
  whole: boolean
  slot: Schemas['WritingAvailability']['slot'] | undefined
  error: WritingPanel['error']
  onAction: (action: WritingAction, request?: string) => void
  onAsk: () => void
}) {
  const { t } = useTranslation('pages')
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState<'rewrite' | 'translate' | null>(null)
  const matches = actionList.filter((action) =>
    t(`writing.actions.${action}`).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()),
  )
  const action = (name: WritingAction, Icon?: typeof Pencil) => (
    <Button
      key={name}
      size="sm"
      variant="ghost"
      className="w-full justify-start px-2"
      onClick={() => onAction(name)}
    >
      {Icon ? <Icon aria-hidden className="size-4" /> : null}
      {t(`writing.actions.${name}`)}
    </Button>
  )
  return (
    <section
      aria-label={t('writing.title')}
      className="glass w-80 max-w-[calc(100vw-var(--space-6))] rounded-lg p-1.5 text-sm"
    >
      <label className="mb-1 flex items-center gap-2 border-b border-border px-2 pb-2 text-fg-subtle">
        <Search aria-hidden className="size-4 shrink-0" />
        <input
          autoFocus
          aria-label={t('writing.search')}
          placeholder={t('writing.search')}
          className="w-full bg-transparent text-fg outline-none placeholder:text-fg-subtle"
          maxLength={500}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' || !query.trim()) return
            if (matches[0]) onAction(matches[0])
            else onAction('custom', query.trim())
          }}
        />
      </label>
      <div className="max-h-[55dvh] overflow-y-auto">
        <p className="px-2 py-1 text-xs font-semibold text-fg-subtle">
          {t(whole ? 'writing.whole' : 'writing.selection')}
        </p>
        {query.trim() ? (
          <>
            {matches.map((name) => action(name))}
            <Button
              size="sm"
              variant="ghost"
              className="w-full justify-start px-2"
              onClick={() => onAction('custom', query.trim())}
            >
              <Sparkles aria-hidden className="size-4" />
              <span className="min-w-0 truncate">
                {t('writing.request', { request: query.trim() })}
              </span>
            </Button>
          </>
        ) : (
          <>
            {first.slice(0, 2).map(([name, Icon]) => action(name, Icon))}
            <Button
              size="sm"
              variant="ghost"
              className="w-full justify-start px-2"
              aria-expanded={group === 'rewrite'}
              onClick={() => setGroup(group === 'rewrite' ? null : 'rewrite')}
            >
              <Pencil aria-hidden className="size-4" />
              {t('writing.rewrite')}
            </Button>
            {group === 'rewrite' ? (
              <div className="pl-6">{rewrites.map((name) => action(name))}</div>
            ) : null}
            {action(first[2][0], first[2][1])}
            <Button
              size="sm"
              variant="ghost"
              className="w-full justify-start px-2"
              aria-expanded={group === 'translate'}
              onClick={() => setGroup(group === 'translate' ? null : 'translate')}
            >
              <Languages aria-hidden className="size-4" />
              {t('writing.translate')}
            </Button>
            {group === 'translate' ? (
              <div className="pl-6">{languages.map((name) => action(name))}</div>
            ) : null}
            <p className="px-2 pt-2 pb-1 text-xs font-semibold text-fg-subtle">
              {t('writing.transform')}
            </p>
            {transforms.map(([name, Icon]) => action(name, Icon))}
          </>
        )}
        {!query.trim() ||
        t('writing.ask').toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()) ? (
          <div className="mt-1 border-t border-border pt-1">
            <Button
              size="sm"
              variant="ghost"
              className="w-full justify-start px-2"
              aria-keyshortcuts="Meta+Shift+J Control+Shift+J"
              onClick={onAsk}
            >
              <MessageCircle aria-hidden className="size-4" />
              {t('writing.ask')}
              <Kbd className="ml-auto" aria-hidden>
                {modKeyLabel()}⇧J
              </Kbd>
            </Button>
          </div>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="px-2 py-1 text-xs text-danger-text">
          {t(`writing.${error}`)}
        </p>
      ) : null}
      <p className="border-t border-border px-2 pt-2 pb-1 text-xs text-fg-subtle">
        {t(slot === 'fast' ? 'writing.fastModel' : 'writing.chatModel')}. {t('writing.menuHelp')}
      </p>
    </section>
  )
}

function ProposalPreview({ blocks }: { blocks: PageBlock[] }) {
  const table = blocks[0]
  if (table?.type === 'table' && table.content?.rows) {
    return (
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-sm">
          <tbody>
            {table.content.rows.map((row, index) => (
              <tr key={index} className={index === 0 ? 'bg-muted font-semibold' : undefined}>
                {row.cells.map((cell, column) => (
                  <td key={column} className="border border-border px-2 py-1">
                    {String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  if (blocks[0]?.type === 'bulletListItem' || blocks[0]?.type === 'checkListItem') {
    return (
      <ul className="mt-2 list-disc pl-5 text-md leading-relaxed">
        {blocks.map((block, index) => (
          <li key={index}>{String(block.content)}</li>
        ))}
      </ul>
    )
  }
  return (
    <div className="mt-2 space-y-2 text-md leading-relaxed break-words">
      {blocks.map((block, index) => (
        <p key={index}>{String(block.content)}</p>
      ))}
    </div>
  )
}

export function WritingSlashNotice({ workspaceSlug }: { workspaceSlug: string }) {
  const { t } = useTranslation('pages')
  return (
    <p className="border-t border-border px-3 py-2 text-xs text-fg-muted" role="note">
      <Trans
        t={t}
        i18nKey="writing.modelNotice"
        components={{
          settings: (
            <Link
              to={paths.settings(workspaceSlug, 'models', 'ws.modelJobs')}
              className="underline"
            />
          ),
        }}
      />
    </p>
  )
}
