import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, useCallback, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'

const GuideEditor = lazyWithRecovery(() => import('@/features/pages/editor/GuideEditor'))

type AgentGuide = Schemas['AgentGuideOut']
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
 * connected to Syna read it first.
 */
export function AgentGuideSection({
  scope,
  editable,
  standalone = false,
  editTo,
}: {
  scope: GuideScope
  editable: boolean
  /** The only content of its page, which names it already. */
  standalone?: boolean
  /** Where a reader who may change the guide does so. */
  editTo?: string
}) {
  const { t } = useTranslation('settings')
  const titleId = useId()
  const queryClient = useQueryClient()
  const notify = useToast()
  const guide = useQuery({ queryKey: agentGuideKeys.guide(scope), queryFn: () => readGuide(scope) })
  const [draft, setDraft] = useState<Content | null>(null)
  const save = useMutation({
    mutationFn: (content: Content) => writeGuide(scope, content),
    onSuccess: (saved) => {
      queryClient.setQueryData(agentGuideKeys.guide(scope), saved)
      setDraft(null)
      notify({ title: t('agentGuide.saved') })
    },
  })
  const change = useCallback((content: Content) => setDraft(content), [])
  const help = t(scope.kind === 'instance' ? 'agentGuide.instanceHelp' : 'agentGuide.projectHelp')

  return (
    <section aria-labelledby={titleId} className={standalone ? 'grid gap-3' : 'mt-12 grid gap-3'}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2
          id={titleId}
          className={standalone ? 'sr-only' : 'font-display text-xl font-semibold tracking-heading'}
        >
          {t('agentGuide.title')}
        </h2>
        {!editable && editTo && (
          <Button asChild variant="ghost" size="sm">
            <Link to={editTo}>{t('agentGuide.edit')}</Link>
          </Button>
        )}
      </div>
      <p className="max-w-(--measure) text-sm text-fg-muted">{help}</p>
      {guide.isPending ? (
        <ListLoading rows={3} />
      ) : guide.isError ? (
        <LoadError error={guide.error} onRetry={() => void guide.refetch()} />
      ) : !editable && !guide.data.markdown ? (
        <p className="text-sm text-fg-subtle">{t('agentGuide.empty')}</p>
      ) : (
        <div className="min-h-32 rounded-md bg-surface px-4 py-3 shadow-[inset_0_0_0_1px_var(--color-border)]">
          <Suspense fallback={<ListLoading rows={3} />}>
            <GuideEditor
              content={guide.data.content}
              editable={editable && !save.isPending}
              dirty={draft !== null}
              onChange={editable ? change : undefined}
              labelledBy={titleId}
            />
          </Suspense>
        </div>
      )}
      {editable && guide.data && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-fg-muted">
            {t('agentGuide.limit', { count: guide.data.max_length })}
          </p>
          <Button
            variant="primary"
            disabled={draft === null}
            loading={save.isPending}
            onClick={() => draft && save.mutate(draft)}
          >
            {t('agentGuide.save')}
          </Button>
        </div>
      )}
      {save.isError && <FormAlert>{errorMessage(save.error)}</FormAlert>}
    </section>
  )
}
