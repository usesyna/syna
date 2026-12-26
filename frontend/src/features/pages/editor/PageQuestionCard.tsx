import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ArrowUp, Check, Copy, CornerDownLeft, MessageCircle, Shield, X } from 'lucide-react'
import type { Level } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { Button, IconButton } from '@/components/ui/Button'
import { paths } from '@/lib/paths'
import type { Schemas } from '@/api/client'
import type { PageEditor } from './schema'
import { askPage, writingError, type WritingError } from './writingApi'
import { answerAnchor } from './writingEditor'

interface Props {
  editor: PageEditor
  pageId: string
  workspaceSlug: string
  language: 'en' | 'it'
  editable: boolean
  levels: Level[]
  blocked: string | null
  close: () => void
  apply: (proposal: string, anchor: string) => Promise<WritingError | undefined>
}

export function PageQuestionCard({
  editor,
  pageId,
  workspaceSlug,
  language,
  editable,
  levels,
  blocked,
  close,
  apply,
}: Props) {
  const { t } = useTranslation('pages')
  const heading = useId()
  const input = useRef<HTMLInputElement>(null)
  const card = useRef<HTMLElement>(null)
  const lastQuestion = useRef<string | null>(null)
  const [withMemory, setWithMemory] = useState(false)
  const [question, setQuestion] = useState('')
  const [asked, setAsked] = useState('')
  const [answer, setAnswer] = useState<Schemas['PageAnswer'] | null>(null)
  const [busy, setBusy] = useState(false)
  const [inserting, setInserting] = useState(false)
  const [insertion, setInsertion] = useState<'ready' | 'inserted' | 'stale'>('ready')
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const anchored = useRef(answerAnchor(editor, editor.prosemirrorState.selection.$head.pos))
  const presented = useRef(editor.prosemirrorState.doc)
  const insertedDoc = useRef<typeof presented.current | null>(null)
  const open = useRef(true)

  useEffect(() => {
    open.current = true
    return () => {
      open.current = false
    }
  }, [])

  useEffect(() => {
    const view = editor.prosemirrorView
    if (!view || !card.current) return
    const element = card.current
    const place = () => {
      const rect = view.dom.getBoundingClientRect()
      element.style.left = `${rect.left}px`
      element.style.width = `${rect.width}px`
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(view.dom)
    window.addEventListener('resize', place)
    const focus = input.current ?? element
    focus.focus()
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', place)
    }
  }, [editor])

  useEffect(
    () =>
      editor.onSelectionChange(() => {
        if (!editor.prosemirrorView?.hasFocus()) return
        anchored.current = answerAnchor(editor, editor.prosemirrorState.selection.$head.pos)
        presented.current = editor.prosemirrorState.doc
      }),
    [editor],
  )

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const next = question.trim()
    if (!next || busy || inserting || blocked) return
    setBusy(true)
    setError('')
    setInsertion('ready')
    setCopied(false)
    setAnswer(null)
    setAsked(next)
    setQuestion('')
    try {
      setAnswer(
        await askPage(pageId, {
          question: next,
          previous_question: next === lastQuestion.current ? null : lastQuestion.current,
          include_memory: withMemory,
          language,
        }),
      )
      lastQuestion.current = next
    } catch (cause) {
      setError(t(`writing.${writingError(cause)}`))
      setQuestion(next)
    } finally {
      setBusy(false)
    }
  }

  async function insert() {
    if (!answer || !editable || insertion !== 'ready' || inserting || blocked) return
    setInserting(true)
    setError('')
    try {
      if (!open.current || !editor.isEditable) return
      if (!editor.prosemirrorState.doc.eq(presented.current)) {
        setError(t('writing.cursorChanged'))
        return
      }
      const error = await apply(answer.proposal, anchored.current)
      if (error) {
        setError(t(`writing.${error}`))
        return
      }
      insertedDoc.current = presented.current = editor.prosemirrorState.doc
      anchored.current = answer.block_id
      setInsertion('inserted')
      const block = editor.prosemirrorView?.dom.querySelector(
        `[data-id="${CSS.escape(answer.block_id)}"]`,
      )
      if (
        block &&
        card.current &&
        block.getBoundingClientRect().bottom > card.current.getBoundingClientRect().top
      )
        block.scrollIntoView({ block: 'start' })
    } catch (cause) {
      setError(t(`writing.${writingError(cause)}`))
    } finally {
      setInserting(false)
    }
  }

  async function copy() {
    if (!answer) return
    try {
      await navigator.clipboard.writeText(answer.text)
      setCopied(true)
    } catch {
      setError(t('writing.copyFailed'))
    }
  }

  const hasCitations = answer?.sources.some((source) => source.item_id)
  const placeholder = t(answer ? 'writing.followUp' : 'writing.question')

  return createPortal(
    <section
      ref={card}
      tabIndex={-1}
      aria-labelledby={heading}
      className="glass fixed bottom-[calc(var(--shell-gap)+var(--bottom-inset))] z-(--z-float) flex max-h-[70dvh] flex-col rounded-xl text-sm outline-none"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          close()
        }
      }}
    >
      <header className="flex flex-wrap items-center gap-2 px-3 pt-3 pb-2">
        <MessageCircle aria-hidden className="size-4 text-secondary-text" />
        <h2 id={heading} className="mr-auto font-display text-md font-semibold tracking-heading">
          {t('writing.ask')}
        </h2>
        {!blocked ? (
          <div
            aria-label={t('writing.answerScope')}
            role="group"
            className="order-last flex gap-1 rounded-md bg-muted p-1 sm:order-0"
          >
            <Button
              size="xs"
              variant="ghost"
              aria-pressed={!withMemory}
              disabled={busy}
              onClick={() => setWithMemory(false)}
            >
              {t('writing.pageOnly')}
            </Button>
            <Button
              size="xs"
              variant="ghost"
              aria-pressed={withMemory}
              disabled={busy}
              onClick={() => setWithMemory(true)}
            >
              {t('writing.pageAndMemory')}
            </Button>
          </div>
        ) : null}
        <IconButton label={t('writing.close')} icon={<X aria-hidden />} onClick={close} />
      </header>
      <div className="min-h-0 overflow-y-auto px-3">
        {blocked ? <p className="pb-3 text-fg-muted">{blocked}</p> : null}
        {asked && !blocked ? (
          <p className="mb-2 ml-auto w-fit max-w-[85%] rounded-lg rounded-br-xs bg-secondary px-3 py-2 text-on-secondary break-words">
            {asked}
          </p>
        ) : null}
        {busy ? (
          <p role="status" className="py-2 text-fg-muted">
            {t('writing.working')}
          </p>
        ) : null}
        {answer && !blocked ? (
          <>
            <div className="rounded-lg border border-border bg-raised px-3 py-2">
              <p className="text-md leading-relaxed whitespace-pre-wrap break-words">
                {answer.text.split(/(\[\d+(?:, \d+)*\])/).map((part, index) =>
                  index % 2 === 0
                    ? part
                    : part
                        .slice(1, -1)
                        .split(', ')
                        .map((number) => (
                          <a
                            key={`${index}-${number}`}
                            href={`#${heading}-source-${number}`}
                            className="ml-1 rounded-xs bg-muted px-1 align-middle text-xs font-semibold text-fg-muted"
                          >
                            {number}
                          </a>
                        )),
                )}
              </p>
              {answer.material_left_out ? (
                <p className="mt-2 flex items-start gap-2 rounded-md bg-warning-soft px-2 py-1.5 text-warning-text">
                  <Shield aria-hidden className="mt-0.5 size-4 shrink-0" />
                  <span>
                    {t('writing.leftOut')}{' '}
                    <Link to={paths.ask(workspaceSlug)} className="underline">
                      {t('writing.openAsk')}
                    </Link>
                  </span>
                </p>
              ) : null}
              <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-border pt-2">
                {insertion === 'inserted' ? (
                  <>
                    <span
                      role="status"
                      className="inline-flex items-center gap-1 text-success-text"
                    >
                      <Check aria-hidden className="size-4" />
                      {t('writing.inserted')}
                    </span>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => {
                        if (!insertedDoc.current?.eq(editor.prosemirrorState.doc)) return
                        if (editor.undo()) {
                          presented.current = editor.prosemirrorState.doc
                          anchored.current = answerAnchor(
                            editor,
                            editor.prosemirrorState.selection.$head.pos,
                          )
                          setInsertion('stale')
                          setQuestion((current) => current || asked)
                          input.current?.focus()
                        }
                      }}
                    >
                      {t('writing.undo')}
                    </Button>
                  </>
                ) : (
                  <>
                    {insertion === 'stale' ? (
                      <span role="status" className="text-fg-muted">
                        {t('writing.insertUndone')}
                      </span>
                    ) : editable ? (
                      <Button
                        size="xs"
                        variant="primary"
                        loading={inserting}
                        onClick={() => void insert()}
                      >
                        <CornerDownLeft aria-hidden className="size-4" />
                        {t(hasCitations ? 'writing.insertCited' : 'writing.insert')}
                      </Button>
                    ) : null}
                    <Button size="xs" variant="ghost" onClick={() => void copy()}>
                      <Copy aria-hidden className="size-4" />
                      {t(copied ? 'writing.copied' : 'writing.copy')}
                    </Button>
                  </>
                )}
              </div>
            </div>
            {answer.sources.length > 0 ? (
              <div className="mt-2">
                <h3 className="text-xs font-semibold text-fg-subtle">{t('writing.sources')}</h3>
                <ol className="mt-1">
                  {answer.sources.map((source) => {
                    const level = levels.find((level) => level.rank === source.level_rank)
                    return (
                      <li
                        id={`${heading}-source-${source.number}`}
                        key={source.number}
                        className="flex scroll-m-2 items-center gap-2 py-1"
                      >
                        <span className="rounded-xs bg-muted px-1 text-xs font-semibold text-fg-muted">
                          {source.number}
                        </span>
                        {source.item_id ? (
                          <Link
                            className="min-w-0 flex-1 truncate hover:underline"
                            to={paths.memory(workspaceSlug, source.item_id)}
                          >
                            {source.title || t('writing.untitledSource')}
                          </Link>
                        ) : (
                          <span className="min-w-0 flex-1 truncate">{t('writing.pageSource')}</span>
                        )}
                        {level ? <LevelTag level={level} plain /> : null}
                      </li>
                    )
                  })}
                </ol>
              </div>
            ) : null}
          </>
        ) : null}
        {error && !blocked ? (
          <p role="alert" className="py-2 text-danger-text">
            {error}
          </p>
        ) : null}
      </div>
      {!blocked ? (
        <form
          onSubmit={submit}
          className="m-3 mt-2 flex gap-2 rounded-lg border border-border-strong bg-raised p-1.5 pl-3 focus-within:border-focus"
        >
          <input
            ref={input}
            aria-label={placeholder}
            placeholder={placeholder}
            maxLength={2000}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            className="min-w-0 flex-1 bg-transparent text-md outline-none placeholder:text-fg-subtle"
          />
          <Button
            type="submit"
            size="sm"
            variant="accent"
            aria-label={t('writing.send')}
            disabled={busy || inserting || !question.trim()}
            className="aspect-square px-0"
          >
            <ArrowUp aria-hidden className="m-0! size-4" />
          </Button>
        </form>
      ) : null}
    </section>,
    document.body,
  )
}
