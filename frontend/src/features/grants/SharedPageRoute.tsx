import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { fullDate, timeAgo } from '@/features/pages/time'
import { retryPublic, SharedView } from '@/features/sharing/public/PublicPage'
import type { SharedSource } from '@/features/sharing/public/PublicPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { grantKeys, readShared, readSharedView, useComment, useDiscussions } from './api'
import type { Discussion } from './api'
import { sharedPath } from './paths'

/** A page or a database shared with this person, and nothing around it. */
export function SharedPageRoute() {
  const { grantId = '', pageId } = useParams()
  return <SharedPage key={grantId} grantId={grantId} pageId={pageId} />
}

function SharedPage({ grantId, pageId }: { grantId: string; pageId: string | undefined }) {
  const { t, i18n } = useTranslation('grants')
  const workspace = useCurrentWorkspace()
  const shared = useQuery({
    queryKey: [...grantKeys.opened(grantId), pageId ?? null],
    queryFn: () => readShared(grantId, pageId),
    retry: retryPublic,
    placeholderData: keepPreviousData,
    // The page is not open for writing here: what changes is read again now and then.
    refetchInterval: 60_000,
  })
  // A refused read never leaves what was shared before on screen.
  const read = shared.isError ? undefined : shared.data
  usePageTitle(
    shared.isError ? t('gone.title') : read ? read.page.title || t('untitled') : t('page.loading'),
  )
  if (shared.isError) {
    return (
      <Page title={t('gone.title')}>
        {isApiError(shared.error, 404) ? (
          <EmptyState titleAs="h2" title={t('gone.heading')} description={t('gone.body')} />
        ) : (
          <FormAlert>{errorMessage(shared.error)}</FormAlert>
        )}
      </Page>
    )
  }
  if (!read) {
    return (
      <div aria-busy className="mx-auto grid w-full max-w-200 gap-4 px-5 pt-10 sm:px-10">
        <span className="sr-only">{t('page.loading')}</span>
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="mt-6 w-full" />
        <Skeleton className="w-4/5" />
      </div>
    )
  }
  const source: SharedSource = {
    key: grantKeys.opened(grantId),
    page: async (id) => (await readShared(grantId, id)).page,
    view: (id, view) => readSharedView(grantId, id, view),
    path: (id) => sharedPath(workspace.slug, grantId, id),
    inApp: true,
    before: (
      <p className="mb-5 text-sm text-fg-muted">
        {[
          t(read.can_comment ? 'page.canComment' : 'page.canRead'),
          read.expires_at
            ? t('page.until', { date: fullDate(read.expires_at, i18n.language) })
            : null,
          read.page.truncated ? t('page.truncated') : null,
        ]
          .filter(Boolean)
          .join(' ')}
      </p>
    ),
    after: read.can_comment
      ? (page) => <Discussions key={page.id} grantId={grantId} pageId={page.id} />
      : undefined,
  }
  return (
    <div className="pb-16">
      <SharedView source={source} data={read.page} />
    </div>
  )
}

/** The discussions this person opened, and a new one. The team's own are not here. */
function Discussions({ grantId, pageId }: { grantId: string; pageId: string }) {
  const { t } = useTranslation('grants')
  const discussions = useDiscussions(grantId, pageId)
  if (discussions.isError) return null
  return (
    <section
      aria-labelledby={`discussions-${pageId}`}
      className="mt-14 grid gap-4 border-t border-border pt-5"
    >
      <div>
        <h2 id={`discussions-${pageId}`} className="text-md font-semibold">
          {t('comments.title')}
        </h2>
        <p className="mt-0.5 text-sm text-fg-muted">{t('comments.lead')}</p>
      </div>
      {(discussions.data ?? []).map((discussion) => (
        <Thread key={discussion.id} grantId={grantId} pageId={pageId} discussion={discussion} />
      ))}
      <Composer
        grantId={grantId}
        pageId={pageId}
        label={t('comments.new')}
        submit={t('comments.send')}
      />
    </section>
  )
}

function Thread({
  grantId,
  pageId,
  discussion,
}: {
  grantId: string
  pageId: string
  discussion: Discussion
}) {
  const { t, i18n } = useTranslation('grants')
  const [answering, setAnswering] = useState(false)
  return (
    <article className="grid gap-3 rounded-md border border-border p-3">
      {discussion.resolved ? (
        <p className="text-xs font-medium text-fg-subtle">{t('comments.resolved')}</p>
      ) : null}
      <ol className="grid gap-3">
        {discussion.comments.map((comment) => (
          <li key={comment.id}>
            <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
              <span className="font-semibold text-fg">
                {comment.mine ? t('comments.you') : (comment.author ?? t('comments.someone'))}
              </span>
              <time dateTime={comment.created_at} className="text-xs text-fg-subtle">
                {timeAgo(comment.created_at, i18n.language)}
              </time>
            </p>
            <p className="mt-0.5 text-sm wrap-anywhere whitespace-pre-wrap text-fg">
              {comment.text}
            </p>
          </li>
        ))}
      </ol>
      {answering ? (
        <Composer
          grantId={grantId}
          pageId={pageId}
          threadId={discussion.id}
          label={t('comments.answer')}
          submit={t('comments.answer')}
          onDone={() => setAnswering(false)}
          autoFocus
        />
      ) : (
        <Button
          size="sm"
          variant="ghost"
          className="justify-self-start"
          onClick={() => setAnswering(true)}
        >
          {t('comments.answer')}
        </Button>
      )}
    </article>
  )
}

function Composer({
  grantId,
  pageId,
  threadId,
  label,
  submit,
  onDone,
  autoFocus,
}: {
  grantId: string
  pageId: string
  threadId?: string
  label: string
  submit: string
  onDone?: () => void
  autoFocus?: boolean
}) {
  const [text, setText] = useState('')
  const comment = useComment(grantId, pageId)
  return (
    <form
      className="grid gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        if (!text.trim()) return
        comment.mutate(
          { text, threadId },
          {
            onSuccess: () => {
              setText('')
              onDone?.()
            },
          },
        )
      }}
    >
      <Textarea
        aria-label={label}
        placeholder={label}
        rows={2}
        maxLength={5000}
        value={text}
        autoFocus={autoFocus}
        onChange={(event) => setText(event.target.value)}
      />
      {comment.isError ? <FormAlert>{errorMessage(comment.error)}</FormAlert> : null}
      <Button
        type="submit"
        size="sm"
        className="justify-self-start"
        disabled={!text.trim()}
        loading={comment.isPending}
      >
        {submit}
      </Button>
    </form>
  )
}
