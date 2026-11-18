import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { AuthorAvatar } from '../message/author'
import { forget, useQuestion } from './answering'
import type { Question } from './answering'

const SYNA = { kind: 'assistant', name: 'Syna', icon: '', userId: null } as const

/**
 * Where Syna's answer will appear: "Syna is answering…" while it is written, then, if
 * nothing came in the time the server allows, a plain sentence and "Ask again".
 */
export function AnsweringRow({
  question,
  onAskAgain,
  onOpen,
  className,
}: {
  question: Question
  /** Sends the asker's question once more, in its thread. */
  onAskAgain?: (body: string) => void
  /** Under a question in the conversation: opens its thread. */
  onOpen?: () => void
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const busy = question.phase === 'waiting' || question.phase === 'answering'
  const minutes = Math.max(1, Math.ceil((question.retryAfter ?? 0) / 60))
  const text = busy
    ? t('assistant.answering')
    : question.phase === 'limited'
      ? t('assistant.limited', { count: minutes })
      : t('assistant.late')
  const body = question.body
  return (
    <div
      role="status"
      aria-busy={busy || undefined}
      data-question={question.messageId}
      className={cn('flex items-start gap-2.5 text-sm', className)}
    >
      <span className={cn('inline-flex py-1', busy && 'motion-safe:animate-pulse')}>
        <AuthorAvatar author={SYNA} size="md" />
      </span>
      <span className="flex min-h-8 min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
        {onOpen && busy ? (
          <button
            type="button"
            onClick={onOpen}
            className="cursor-pointer rounded-xs text-fg-subtle hover:text-fg-muted focus-visible:shadow-focus focus-visible:outline-none"
          >
            {text}
          </button>
        ) : (
          <span className="text-fg-subtle">{text}</span>
        )}
        {busy ? null : (
          <span className="flex items-center gap-1">
            {question.phase === 'late' && body && onAskAgain ? (
              <Button
                size="sm"
                onClick={() => {
                  forget(question.messageId)
                  onAskAgain(body)
                }}
              >
                {t('assistant.askAgain')}
              </Button>
            ) : null}
            <Button size="sm" variant="ghost" onClick={() => forget(question.messageId)}>
              {t('assistant.dismiss')}
            </Button>
          </span>
        )}
      </span>
    </div>
  )
}

/** Under a question in the conversation, while its answer is awaited: the same row, opening the thread. */
export function QuestionLine({
  messageId,
  openThread,
  onAskAgain,
}: {
  messageId: string
  openThread: (rootId: string) => void
  onAskAgain: (body: string) => void
}) {
  const question = useQuestion(messageId)
  if (!question) return null
  return (
    <AnsweringRow
      question={question}
      onOpen={() => openThread(question.rootId)}
      onAskAgain={onAskAgain}
      className="mt-1"
    />
  )
}
