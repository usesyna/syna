import { useQueryClient } from '@tanstack/react-query'
import { ArrowUp } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Textarea } from '@/components/ui/Input'
import { invalidateConversations } from '@/features/ask/api'
import type { AskSource, AskTurn } from '@/features/ask/api'
import { askPaths } from '@/features/ask/paths'
import { ScopePlacesContext } from '@/features/ask/scope'
import type { ScopePlaces } from '@/features/ask/scope'
import { useSourceTargets } from '@/features/ask/sourceLinks'
import { Turn } from '@/features/ask/Turn'
import type { TurnContext, TurnView } from '@/features/ask/Turn'
import { useLiveAnswer } from '@/features/ask/useLiveAnswer'
import { paths } from '@/lib/paths'

const SUGGESTIONS = ['main', 'decisions', 'start'] as const

/**
 * The first question, asked in the guide itself: the field, a few ways to begin, then the
 * answer with its sources, as Ask shows them. The question reads the project the guide had the
 * person write in, else the whole workspace.
 */
export function InlineAsk({
  workspace,
  project,
  admin,
  onAsked,
}: {
  workspace: Workspace
  /** Where the first page was written from the guide, if it was. */
  project: Pick<Project, 'id'> | undefined
  admin: boolean
  /** A question was answered and saved: the guide keeps showing it. */
  onAsked: () => void
}) {
  const { t } = useTranslation('home')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // The guide asks in this workspace: its projects, which the guide reads already, place the
  // sources as Ask does.
  const projects = useProjects(workspace.id)
  const places = useMemo<ScopePlaces>(
    () => ({ workspaces: [workspace], projects: projects.data ?? [], pending: projects.isPending }),
    [workspace, projects.data, projects.isPending],
  )
  const targets = useSourceTargets(places)
  const input = useRef<HTMLTextAreaElement>(null)
  const [draft, setDraft] = useState('')
  const [saved, setSaved] = useState<TurnView | null>(null)
  const live = useLiveAnswer({
    onResult: (turn: AskTurn, answered) => {
      setSaved({
        key: answered.key,
        question: turn.question,
        query: answered.query,
        phase: 'done',
        text: turn.answer ?? '',
        sources: turn.sources,
        mode: turn.mode,
        turn,
        steps: turn.steps,
        proposals: turn.proposals,
      })
      void invalidateConversations(queryClient)
      onAsked()
    },
    onRestore: (question) => setDraft(question),
  })

  const ask = (text: string) => {
    const question = text.trim()
    if (!question || live.busy) return
    setDraft('')
    // One answer in the answer mode: the guide shows what the sources say, nothing is proposed.
    void live.ask({
      question,
      mode: 'answer',
      workspace_id: workspace.id,
      project_id: project?.id ?? null,
    })
  }
  const fill = (text: string) => {
    setDraft(text)
    input.current?.focus()
  }
  const open = (source: AskSource) => {
    const found = targets.target(source)
    if (found.kind === 'link') void navigate(found.href)
    else if (found.kind === 'panel') void navigate(paths.memory(workspace.slug, found.itemId))
  }
  const context: TurnContext = {
    conversationId: saved?.turn?.conversation_id ?? null,
    canWiden: false,
    isAdmin: admin,
    seesHealth: false,
    logs: false,
    answerActions: null,
    onAskAgain: ask,
    onRephrase: fill,
    onWiden: ask,
    onOpenSource: open,
  }
  const view: TurnView | null = live.live ? { ...live.live, turn: null } : saved
  const notice = live.notice

  return (
    <ScopePlacesContext.Provider value={places}>
      <div className="grid gap-3">
        {notice ? (
          <p role="alert" className="text-sm text-warning-text">
            {notice.kind === 'rate' ? t('checklist.ask.rate') : errorMessage(notice.error)}
          </p>
        ) : null}
        {view ? (
          <Turn key={view.key} view={view} context={context} position={{ index: 1, count: 1 }} />
        ) : null}
        <form
          onSubmit={(event) => {
            event.preventDefault()
            ask(draft)
          }}
          className="grid gap-2"
        >
          <label htmlFor="checklist-question" className="sr-only">
            {t('checklist.ask.label')}
          </label>
          <Textarea
            id="checklist-question"
            ref={input}
            rows={2}
            maxLength={2000}
            value={draft}
            placeholder={t('checklist.ask.placeholder')}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing) return
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                ask(draft)
              }
            }}
          />
          {view ? null : (
            <ul className="flex flex-wrap gap-1.5" aria-label={t('checklist.ask.suggestions')}>
              {SUGGESTIONS.map((suggestion) => (
                <li key={suggestion}>
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    onClick={() => fill(t(`checklist.ask.suggestion.${suggestion}`))}
                  >
                    {t(`checklist.ask.suggestion.${suggestion}`)}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <p className="min-w-0 flex-1 basis-48 text-sm text-fg-muted">
              {t('checklist.ask.note')}
            </p>
            {saved?.turn ? (
              <Link
                to={askPaths.conversation(workspace.slug, saved.turn.conversation_id)}
                className="text-sm font-semibold underline underline-offset-4"
              >
                {t('checklist.ask.continue')}
              </Link>
            ) : null}
            <Button type="submit" size="sm" disabled={live.busy || draft.trim() === ''}>
              <ArrowUp aria-hidden />
              {t('checklist.ask.send')}
            </Button>
          </div>
        </form>
      </div>
    </ScopePlacesContext.Provider>
  )
}
