import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useUntilWords } from '@/features/people/ends'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatList } from '@/lib/format'
import { useAnswerFor, useReviewToAnswer } from './api'
import type { ReviewList, ReviewPerson } from './api'

const touch = 'max-[760px]:h-11'
const HOLDS = [
  'responsible',
  'owner',
  'admin',
  'editor',
  'viewer',
  'people',
  'ai',
  'security',
] as const
type Held = (typeof HOLDS)[number]

const left = (list: ReviewList) =>
  list.people.filter((person) => person.can_answer && person.answer === null).length

/** /w/:workspace/access-review: the lists the person answers for, and for an owner the others. */
export function ReviewPage() {
  const { t } = useTranslation('accessReview')
  const workspace = useCurrentWorkspace()
  const review = useReviewToAnswer(workspace.id)
  const [answered, setAnswered] = useState(false)
  usePageTitle(t('title'))

  const lists = review.data?.lists ?? []
  // What was to answer stays in its place once answered, to look at it again.
  const [seen, setSeen] = useState<string[]>([])
  const fresh = lists.filter((list) => list.is_yours && !seen.includes(list.id))
  if (fresh.length) setSeen([...seen, ...fresh.map((list) => list.id)])
  const yours = lists.filter((list) => seen.includes(list.id))
  const others = lists.filter((list) => !seen.includes(list.id) && left(list))
  const done = lists.filter((list) => !seen.includes(list.id) && !left(list))
  const waiting = lists.some((list) => list.is_yours)
  const draw = (list: ReviewList) => (
    <List key={list.id} list={list} onAnswered={() => setAnswered(true)} />
  )
  return (
    <Page title={t('title')} lead={waiting ? t('lead') : undefined}>
      {review.isPending ? (
        <ListLoading rows={5} />
      ) : review.isError ? (
        <LoadError error={review.error} onRetry={() => void review.refetch()} />
      ) : (
        <div className="grid gap-10">
          {waiting ? null : (
            <p role="status" className="text-fg-muted">
              {t(answered || done.length ? 'done' : 'none')}
            </p>
          )}
          {yours.length ? <div>{yours.map(draw)}</div> : null}
          {others.length ? (
            <section>
              <h2 className="text-md font-[650]">{t('others')}</h2>
              <p className="mt-0.5 mb-2 max-w-(--measure) text-sm text-fg-muted">
                {t('othersHelp')}
              </p>
              {others.map(draw)}
            </section>
          ) : null}
          {done.length ? (
            <section>
              <h2 className="mb-2 text-md font-[650]">{t('answered')}</h2>
              {done.map(draw)}
            </section>
          ) : null}
        </div>
      )}
    </Page>
  )
}

function List({ list, onAnswered }: { list: ReviewList; onAnswered: () => void }) {
  const { t, i18n } = useTranslation('accessReview')
  const [open, setOpen] = useState(list.is_yours)
  const waiting = left(list)
  // Also in a list where the person answers for some, and somebody else for the others.
  const others = list.people.some(
    (person) => person.can_answer && person.answer === null && !person.is_yours,
  )
  return (
    <div className="border-t border-border last:border-b">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="flex min-h-12 w-full cursor-pointer items-center gap-2 rounded-sm py-2 text-left outline-none focus-visible:shadow-focus"
        >
          <ChevronRight
            aria-hidden
            className={`size-4 shrink-0 text-fg-subtle transition-[rotate] duration-(--duration-base) ease-spring ${open ? 'rotate-90' : ''}`}
          />
          <span className="min-w-0 flex-1 leading-snug">
            <span className="block font-semibold wrap-anywhere">
              {t(list.kind, { name: list.name })}
            </span>
            {list.waiting_for.length && others ? (
              <span className="block text-sm text-fg-muted wrap-anywhere">
                {t('waitingFor', { people: formatList(list.waiting_for, i18n.language) })}
              </span>
            ) : null}
          </span>
          {waiting ? (
            <span className="shrink-0 text-sm text-fg-muted">{t('left', { count: waiting })}</span>
          ) : null}
        </button>
      </h3>
      {open ? (
        <div className="pb-5 pl-6">
          <p className="mb-1 max-w-(--measure) text-sm text-fg-muted">{t(`${list.kind}Help`)}</p>
          <ul className="divide-y divide-border">
            {list.people.map((person) => (
              <Person key={person.id} person={person} list={list} onAnswered={onAnswered} />
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}

function Person({
  person,
  list,
  onAnswered,
}: {
  person: ReviewPerson
  list: ReviewList
  onAnswered: () => void
}) {
  const { t } = useTranslation('accessReview')
  const workspace = useCurrentWorkspace()
  const answer = useAnswerFor(workspace.id)
  const until = useUntilWords()
  const me = useMe().data
  const [asking, setAsking] = useState(false)
  const { name } = person

  const give = (what: 'keep' | 'remove') =>
    answer.mutate(
      { id: person.id, answer: what, by: me?.user.name },
      {
        onSuccess: () => {
          setAsking(false)
          onAnswered()
        },
      },
    )

  const held = person.holds.filter((item): item is Held =>
    (HOLDS as readonly string[]).includes(item),
  )
  const has = [
    ...(held.length ? held.map((item) => t(`holds.${item}`)) : [t('holds.member')]),
    ...(person.ends_on ? [until(person.ends_on)] : []),
    ...(person.is_external ? [t('external')] : []),
  ].join(', ')
  const said =
    person.answer === 'remove'
      ? person.answered_by
        ? t('removedBy', { name: person.answered_by })
        : t('removed')
      : !person.is_there
        ? t(list.in_trash ? 'inTrash' : 'gone')
        : person.answer === 'keep'
          ? person.answered_by
            ? t('keptBy', { name: person.answered_by })
            : t('kept')
          : person.can_answer
            ? null
            : t(person.user_id === me?.user.id ? 'yourself' : 'notYours')

  return (
    <li className="py-2">
      <div className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-2">
        <Avatar name={name} userId={person.user_id ?? undefined} size="sm" decorative />
        <span className="min-w-0 flex-[1_1_11rem] leading-snug">
          <span className="block text-md wrap-anywhere">{name}</span>
          <span className="block text-sm text-fg-muted wrap-anywhere">{has}</span>
        </span>
        <span className="flex flex-wrap items-center gap-2">
          {said ? <span className="text-sm text-fg-muted">{said}</span> : null}
          {person.can_answer && person.answer === null ? (
            <Button
              size="sm"
              className={touch}
              aria-label={t('keepOf', { name })}
              loading={answer.isPending && answer.variables.answer === 'keep'}
              disabled={answer.isPending}
              onClick={() => give('keep')}
            >
              {t('keep')}
            </Button>
          ) : null}
          {person.can_remove ? (
            <Button
              size="sm"
              variant="ghost"
              className={touch}
              aria-label={t('removeOf', { name })}
              disabled={answer.isPending}
              onClick={() => {
                answer.reset()
                setAsking(true)
              }}
            >
              {t('remove')}
            </Button>
          ) : null}
        </span>
      </div>
      {answer.isError && !asking ? <FormAlert>{errorMessage(answer.error)}</FormAlert> : null}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('ask.title', { name })}
        confirmLabel={t('ask.confirm')}
        destructive
        pending={answer.isPending}
        error={answer.error}
        onConfirm={() => give('remove')}
      >
        <p>{t(`ask.${list.kind}`, { name, list: list.name })}</p>
      </ConfirmDialog>
    </li>
  )
}
