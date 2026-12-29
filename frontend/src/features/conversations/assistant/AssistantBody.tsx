import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole } from '@/api/hooks'
import { MemoryCitationView } from '@/features/pages/editor/ReferenceChips'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { MessageBody } from '../message/MessageBody'
import { numberCitations, readReply } from './replies'
import type { Source } from './replies'

const linkClass =
  'font-medium text-secondary-text underline decoration-secondary-text/40 underline-offset-2 hover:decoration-secondary-text'

function SourceList({ sources }: { sources: Source[] }) {
  const { t } = useTranslation('conversations')
  return (
    <div className="mt-2">
      <p className="text-xs font-semibold text-fg-subtle">{t('assistant.sources')}</p>
      <ol className="mt-1 grid gap-1">
        {sources.map((source) => (
          <li key={source.number} className="flex items-baseline gap-1.5 text-sm">
            <span
              aria-hidden
              className="inline-grid h-4 min-w-4 place-items-center rounded-xs bg-muted px-0.75 text-2xs leading-none font-bold text-fg-muted tabular-nums"
            >
              {source.number}
            </span>
            <span className="sr-only">{t('assistant.source', { number: source.number })}</span>
            <span className="min-w-0 flex-1">
              <MemoryCitationView itemId={source.itemId} />
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

/**
 * What Syna wrote, in the reader's language: an answer with its numbered sources, or a
 * plain sentence for every other outcome, with where to go next when there is somewhere.
 */
export function AssistantBody({
  body,
  me,
  withheld = false,
  className,
}: {
  body: string
  me: string
  withheld?: boolean
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  if (withheld) return <MessageBody body={body} me={me} withheld className={className} />
  const reply = readReply(body)
  const prose = cn('text-[0.9375rem] leading-[1.55] text-fg', className)
  switch (reply.outcome) {
    case null:
      return <MessageBody body={body} me={me} className={className} />
    case 'answered':
      return (
        <div className={className}>
          <MessageBody body={numberCitations(reply.text, reply.sources)} me={me} />
          <SourceList sources={reply.sources} />
        </div>
      )
    case 'sources_only':
      return (
        <div className={className}>
          <p className={prose}>{t('assistant.reply.sources_only')}</p>
          <SourceList sources={reply.sources} />
        </div>
      )
    case 'not_covered':
      return (
        <p className={prose}>
          {t('assistant.reply.not_covered')}
          {isGuest(workspace) ? null : (
            <>
              {' '}
              <Link to={paths.ask(workspace.slug)} className={linkClass}>
                {t('assistant.askPrivately')}
              </Link>
            </>
          )}
        </p>
      )
    case 'no_model':
      return (
        <p className={prose}>
          {t('assistant.reply.no_model')}
          {isAdminRole(workspace.role) ? (
            <>
              {' '}
              <Link
                to={paths.settings(workspace.slug, 'models', 'ws.modelAnswers')}
                className={linkClass}
              >
                {t('assistant.openModels')}
              </Link>
            </>
          ) : null}
        </p>
      )
    default:
      return <p className={prose}>{t(`assistant.reply.${reply.outcome}`)}</p>
  }
}
