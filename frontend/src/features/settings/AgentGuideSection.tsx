import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, useCallback, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, ApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import {
  AgentGuidePreview,
  BaseGuide,
  characters,
  GuideEdited,
  GuideEditor,
  GuideOutline,
  GuideStatus,
  useBaseGuide,
  useOutline,
  withParagraphs,
} from './AgentGuideParts'
import type { PreviewPart } from './AgentGuideParts'
import { GuideBody } from './GuideBody'

export type AgentGuide = Schemas['AgentGuideOut']
type GuideText = Schemas['AgentGuideText']
type Content = Record<string, unknown>

/** The guide of the whole server, or of one project. */
export type GuideScope = { kind: 'instance' } | { kind: 'project'; projectId: string }

export const agentGuideKeys = {
  guide: (scope: GuideScope) =>
    ['agent-guide', scope.kind === 'instance' ? 'instance' : scope.projectId] as const,
}

function readGuide(scope: GuideScope): Promise<AgentGuide> {
  return scope.kind === 'instance'
    ? unwrap(api.GET('/api/v1/instance/agent-guide'))
    : unwrap(
        api.GET('/api/v1/projects/{project_id}/agent-guide', {
          params: { path: { project_id: scope.projectId } },
        }),
      )
}

/** The guide of the server or of a project, for who may read it. */
export function useAgentGuide(scope: GuideScope) {
  return useQuery({ queryKey: agentGuideKeys.guide(scope), queryFn: () => readGuide(scope) })
}

/** A guide as agents would read it, without keeping it: a draft's Markdown, or some Markdown's
 * document for the editor. */
function previewGuide(body: { content: Content } | { markdown: string }): Promise<GuideText> {
  return unwrap(api.POST('/api/v1/instance/agent-guide/preview', { body }))
}

/** What was typed and not saved yet: closing the line it is written in does not lose it. */
function useDraft(scope: GuideScope) {
  const queryClient = useQueryClient()
  const id = scope.kind === 'instance' ? 'instance' : scope.projectId
  const [draft, setDraft] = useState<Content | null>(
    () => queryClient.getQueryData<Content>(['agent-guide', 'draft', id]) ?? null,
  )
  const change = useCallback(
    (next: Content | null) => {
      setDraft(next)
      const queryKey = ['agent-guide', 'draft', id]
      // Kept until it is saved or discarded, however long the line stays closed.
      queryClient.setQueryDefaults(queryKey, { gcTime: Infinity })
      queryClient.setQueryData<Content | null>(queryKey, next)
    },
    [queryClient, id],
  )
  return [draft, change] as const
}

// How long the text rests before its Markdown is counted again.
const COUNT_DELAY_MS = 400

/** A draft as agents would read it: its Markdown once counted, or why it could not be. */
export interface DraftCount {
  /** Null while there is no draft, or it is still being counted. */
  markdown: string | null
  /** Why it could not be counted this time, to be tried again. */
  error: unknown
  /** Set when the draft is too long to count at all, with its length when the server gave it:
   * counting it again would fail again. */
  tooLong: { length: number | null } | null
  retry: () => void
}

function tooLongError(error: unknown): { length: number | null } | null {
  if (!(error instanceof ApiError) || error.code !== 'agent_guide.too_long') return null
  const length = error.params.length
  return { length: typeof length === 'number' ? length : null }
}

/** The Markdown of a draft, once typing pauses. */
function useDraftMarkdown(draft: Content | null): DraftCount {
  const [counted, setCounted] = useState<
    { draft: Content; markdown: string } | { draft: Content; error: unknown } | null
  >(null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (draft === null) return
    let current = true
    const timer = setTimeout(() => {
      previewGuide({ content: draft })
        .then((text) => {
          if (current) setCounted({ draft, markdown: text.markdown })
        })
        .catch((error: unknown) => {
          if (current) setCounted({ draft, error })
        })
    }, COUNT_DELAY_MS)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [draft, attempt])
  const mine = draft !== null && counted?.draft === draft ? counted : null
  const failed = mine && 'error' in mine ? mine.error : null
  const tooLong = tooLongError(failed)
  return {
    markdown: mine && 'markdown' in mine ? mine.markdown : null,
    error: tooLong ? null : failed,
    tooLong,
    retry: () => {
      setCounted(null)
      setAttempt((value) => value + 1)
    },
  }
}

function writeGuide(scope: GuideScope, content: Content): Promise<AgentGuide> {
  return scope.kind === 'instance'
    ? unwrap(api.PUT('/api/v1/instance/agent-guide', { body: { content } }))
    : unwrap(
        api.PUT('/api/v1/projects/{project_id}/agent-guide', {
          params: { path: { project_id: scope.projectId } },
          body: { content },
        }),
      )
}

/**
 * What the people who manage the server or a project tell the agents that work there, written
 * with the page editor. It is a setting, not a page: search and the memory never see it. Agents
 * connected to Syna read the base guide of Syna first, then the server's, then the project's.
 * Those who may change it see what an agent receives, a count of its characters as they type,
 * an outline to start from and who changed it last.
 */
export function AgentGuideSection({
  scope,
  editable,
  standalone = false,
  editTo,
}: {
  scope: GuideScope
  editable: boolean
  /** Inside a line of the settings, which names it already: only the text and its buttons. */
  standalone?: boolean
  /** Where a reader who may change the guide does so. */
  editTo?: string
}) {
  const { t, i18n } = useTranslation('settings')
  const titleId = useId()
  const queryClient = useQueryClient()
  const notify = useToast()
  const guide = useAgentGuide(scope)
  const [draft, setDraft] = useDraft(scope)
  // A text the editor opens with instead of the saved one (the outline, a draft left before),
  // and a new editor for it, or for the saved text again once a draft is discarded.
  const [seed, setSeed] = useState<Content | null>(draft)
  const [editorKey, setEditorKey] = useState(0)
  const save = useMutation({
    mutationFn: (content: Content) => writeGuide(scope, content),
    onSuccess: (saved) => {
      queryClient.setQueryData(agentGuideKeys.guide(scope), saved)
      setDraft(null)
      setSeed(null)
      notify({ title: t(standalone ? 'serverAgents.guide.saved' : 'agentGuide.saved') })
    },
  })
  const outline = useOutline()
  // The editor waits while the outline comes: it never replaces what the person typed.
  const start = useMutation({
    mutationFn: () => previewGuide({ markdown: outline }),
    onSuccess: (text) => {
      const content = withParagraphs(text.content)
      setSeed(content)
      setDraft(content)
      setEditorKey((key) => key + 1)
    },
  })
  const change = useCallback((content: Content) => setDraft(content), [setDraft])
  const discard = () => {
    setDraft(null)
    setSeed(null)
    setEditorKey((key) => key + 1)
    save.reset()
  }
  const counted = useDraftMarkdown(draft)
  // The list of project guides of the server's settings leads here.
  const section = useRef<HTMLElement>(null)
  const loaded = guide.isSuccess
  useEffect(() => {
    if (loaded && window.location.hash === '#agent-guide') section.current?.scrollIntoView?.()
  }, [loaded])
  const help = t(scope.kind === 'instance' ? 'agentGuide.instanceHelp' : 'agentGuide.projectHelp')

  const saved = guide.data?.markdown ?? ''
  // The text as agents would read it now: the draft once counted, the saved guide otherwise.
  const current = draft === null ? saved : counted.markdown
  const over = draft === null ? null : counted.tooLong
  const length = over ? over.length : current === null ? null : characters(current)
  const maxLength = guide.data?.max_length ?? 0
  const tooLong = over !== null || (length !== null && length > maxLength)
  const state = save.isPending ? 'saving' : draft !== null ? 'unsaved' : 'saved'

  if (standalone) {
    if (guide.isPending) return <ListLoading rows={3} />
    if (guide.isError) return <LoadError error={guide.error} onRetry={() => void guide.refetch()} />
    return (
      <GuideBody
        scope={scope}
        guide={guide.data}
        justSaved={save.isSuccess}
        unsaved={draft !== null}
        editor={
          <Suspense fallback={<ListLoading rows={3} />}>
            <GuideEditor
              key={editorKey}
              content={seed ?? guide.data.content}
              editable={editable && !save.isPending && !start.isPending}
              dirty={draft !== null}
              onChange={editable ? change : undefined}
              labelledBy={titleId}
            />
          </Suspense>
        }
        titleId={titleId}
        length={length}
        tooLong={tooLong}
        counted={counted}
        own={editable ? current : saved}
        error={save.error ?? start.error}
        saving={save.isPending}
        starting={start.isPending}
        onSave={() => draft && save.mutate(draft)}
        onDiscard={discard}
        onOutline={editable && !saved && draft === null ? () => start.mutate() : undefined}
      />
    )
  }

  return (
    <section
      ref={section}
      id="agent-guide"
      aria-labelledby={titleId}
      className="mt-12 grid scroll-mt-4 gap-4"
    >
      <div className="grid gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id={titleId} className="font-display text-xl font-semibold tracking-heading">
            {t('agentGuide.title')}
          </h2>
          {!editable && editTo && (
            <Button asChild variant="ghost" size="sm">
              <Link to={editTo}>{t('agentGuide.edit')}</Link>
            </Button>
          )}
        </div>
        <p className="max-w-(--measure) text-sm text-fg-muted">{help}</p>
        {editable && guide.data && (
          <GuideEdited editedAt={guide.data.edited_at} editedBy={guide.data.edited_by?.name} />
        )}
      </div>
      <BaseGuide />
      {guide.isPending ? (
        <ListLoading rows={3} />
      ) : guide.isError ? (
        <LoadError error={guide.error} onRetry={() => void guide.refetch()} />
      ) : !editable && !guide.data.markdown ? (
        <p className="text-sm text-fg-subtle">{t('agentGuide.empty')}</p>
      ) : (
        <>
          {editable && (
            <GuideOutline
              defaultOpen={!saved}
              onUse={!saved && draft === null ? () => start.mutate() : undefined}
              busy={start.isPending}
            />
          )}
          <div className="grid gap-2">
            {editable && (
              <h3 className="text-sm font-semibold">
                {t(scope.kind === 'instance' ? 'agentGuide.ownInstance' : 'agentGuide.ownProject')}
              </h3>
            )}
            <div className="min-h-32 rounded-md bg-surface px-4 py-3 shadow-[inset_0_0_0_1px_var(--color-border)]">
              <Suspense fallback={<ListLoading rows={3} />}>
                <GuideEditor
                  key={editorKey}
                  content={seed ?? guide.data.content}
                  editable={editable && !save.isPending && !start.isPending}
                  dirty={draft !== null}
                  onChange={editable ? change : undefined}
                  labelledBy={titleId}
                />
              </Suspense>
            </div>
          </div>
        </>
      )}
      {editable && guide.data && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p
            className={cn('text-xs tabular-nums', tooLong ? 'text-danger-text' : 'text-fg-muted')}
            aria-live="polite"
          >
            {counted.error && draft !== null
              ? t('agentGuide.countFailed')
              : length === null
                ? over
                  ? t('agentGuide.overLimit', { max: formatNumber(maxLength, i18n.language) })
                  : t('agentGuide.counting')
                : t('agentGuide.count', {
                    length: formatNumber(length, i18n.language),
                    max: formatNumber(maxLength, i18n.language),
                  })}
            {tooLong && ` ${t('agentGuide.tooLong')}`}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <GuideStatus state={state} />
            {counted.error !== null && draft !== null && (
              <Button variant="ghost" onClick={counted.retry}>
                {t('agentGuide.countRetry')}
              </Button>
            )}
            {draft !== null && (
              <Button variant="ghost" disabled={save.isPending} onClick={discard}>
                {t('agentGuide.discard')}
              </Button>
            )}
            <Button
              variant="primary"
              disabled={draft === null || length === null || tooLong}
              loading={save.isPending}
              onClick={() => draft && save.mutate(draft)}
            >
              {t('agentGuide.save')}
            </Button>
          </div>
        </div>
      )}
      {save.isError && <FormAlert>{errorMessage(save.error)}</FormAlert>}
      {start.isError && <FormAlert>{errorMessage(start.error)}</FormAlert>}
      {guide.data && (
        <ReceivedPreview
          scope={scope}
          own={editable ? current : saved}
          ownError={editable && draft !== null ? counted.error : null}
          ownTooLong={editable && over !== null}
          onRetryOwn={counted.retry}
        />
      )}
    </section>
  )
}

/** What an agent receives where this guide applies: the base guide, the server's guide and, in
 * a project, the project's; ``own`` is this guide as it stands, null while it is counted. */
function ReceivedPreview({
  scope,
  own,
  ownError,
  ownTooLong,
  onRetryOwn,
}: {
  scope: GuideScope
  own: string | null
  ownError: unknown
  ownTooLong: boolean
  onRetryOwn: () => void
}) {
  const { t } = useTranslation('settings')
  const base = useBaseGuide()
  const instance = useQuery({
    queryKey: agentGuideKeys.guide({ kind: 'instance' }),
    queryFn: () => readGuide({ kind: 'instance' }),
    enabled: scope.kind === 'project',
  })
  const mine = {
    markdown: own,
    error: ownError,
    onRetry: onRetryOwn,
    note: ownTooLong ? t('agentGuide.preview.tooLong') : undefined,
  }
  const parts: PreviewPart[] = [
    {
      key: 'base',
      label: t('agentGuide.base.title'),
      markdown: base.data?.markdown ?? null,
      error: base.error,
      onRetry: () => void base.refetch(),
      lang: 'en',
    },
    {
      key: 'instance',
      label: t('agentGuide.preview.instance'),
      ...(scope.kind === 'instance'
        ? mine
        : {
            markdown: instance.data?.markdown ?? null,
            error: instance.error,
            onRetry: () => void instance.refetch(),
          }),
    },
  ]
  if (scope.kind === 'project') {
    parts.push({ key: 'project', label: t('agentGuide.preview.project'), ...mine })
  }
  return <AgentGuidePreview parts={parts} />
}
