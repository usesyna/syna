import { RotateCcw, UserRound, UserSearch } from 'lucide-react'
import { Fragment } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import type { AskPerson, AskSource, AskTurn } from './api'
import { useSourceTargets } from './sourceLinks'

const linkClasses =
  'rounded-xs font-medium text-fg wrap-anywhere underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none'

/**
 * Who to ask, instead of an answer: each person with what they did in what the reader sees.
 * The names come only with the answer itself: a saved turn finds them again when asked to.
 */
export function People({
  turn,
  onAskAgain,
  onOpen,
}: {
  turn: AskTurn
  onAskAgain: (question: string) => void
  onOpen: (source: AskSource) => void
}) {
  const { t } = useTranslation('ask')
  const again = (
    <Button size="sm" onClick={() => onAskAgain(turn.question)}>
      <RotateCcw aria-hidden />
      {t('people.again')}
    </Button>
  )
  if (!turn.people)
    return (
      <Quiet icon={UserRound} title={t('people.notKept')} actions={again}>
        {t('people.notKeptBody')}
      </Quiet>
    )
  if (!turn.people.length)
    return (
      <Quiet icon={UserSearch} title={t('people.nobody')}>
        {t('people.nobodyBody')}
      </Quiet>
    )
  return (
    <>
      <p className="text-md leading-relaxed text-fg">{t('people.lead')}</p>
      <ul className="mt-1 divide-y divide-border">
        {turn.people.map((person) => (
          <li
            key={person.user_id}
            className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2.5 py-2.5 text-sm"
          >
            <Avatar
              name={person.name}
              userId={person.user_id}
              photo={person.avatar_url}
              size="lg"
              decorative
            />
            <div className="min-w-0 self-center">
              <p className="text-md leading-snug font-semibold wrap-anywhere text-fg">
                {person.name}
              </p>
              {person.ask_about ? (
                <p className="mt-0.5 wrap-anywhere text-fg-muted">
                  {t('people.askAbout')} <q className="text-fg">{person.ask_about}</q>
                </p>
              ) : null}
              <Reasons person={person} onOpen={onOpen} />
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-1 max-w-(--measure) text-xs text-fg-subtle">{t('people.note')}</p>
    </>
  )
}

/** "Decided Prices 2026, wrote Supplier terms", each title leading to what it names. */
function Reasons({ person, onOpen }: { person: AskPerson; onOpen: (source: AskSource) => void }) {
  const { t } = useTranslation('ask')
  const { target } = useSourceTargets()
  if (!person.reasons.length) return null
  return (
    <p className="mt-0.5 text-fg-muted first-letter:uppercase">
      {person.reasons.map((reason, index) => {
        // Where a source opens needs only the ids of what it is.
        const source = { ...reason, state: 'available' } as unknown as AskSource
        const title = reason.title || t('sources.untitled')
        const opens = target(source)
        return (
          <Fragment key={reason.item_id}>
            {index ? ', ' : null}
            {t(`people.did.${reason.did}`)}{' '}
            {opens.kind === 'link' ? (
              <Link to={opens.href} className={linkClasses}>
                {title}
              </Link>
            ) : opens.kind === 'panel' ? (
              <button
                type="button"
                aria-haspopup="dialog"
                onClick={() => onOpen(source)}
                className={`${linkClasses} cursor-pointer text-left`}
              >
                {title}
              </button>
            ) : (
              <span className="font-medium wrap-anywhere text-fg">{title}</span>
            )}
          </Fragment>
        )
      })}
    </p>
  )
}

function Quiet({
  icon: Icon,
  title,
  children,
  actions,
}: {
  icon: typeof UserRound
  title: string
  children: ReactNode
  actions?: ReactNode
}) {
  return (
    <div className="grid grid-cols-[1rem_minmax(0,1fr)] gap-x-2.5">
      <Icon aria-hidden className="mt-0.5 size-4 text-fg-subtle" />
      <div>
        <p className="leading-snug font-semibold text-fg">{title}</p>
        <p className="mt-0.5 max-w-(--measure) text-sm text-fg-muted">{children}</p>
        {actions ? <div className="mt-2.5">{actions}</div> : null}
      </div>
    </div>
  )
}
