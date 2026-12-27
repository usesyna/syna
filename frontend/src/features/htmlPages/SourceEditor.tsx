import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { html } from '@codemirror/lang-html'
import { bracketMatching, HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { Annotation, EditorState, Transaction } from '@codemirror/state'
import { EditorView, keymap, lineNumbers } from '@codemirror/view'
import { tags } from '@lezer/highlight'
import { useEffect, useEffectEvent, useRef } from 'react'
import { noteTyping } from '@/features/app/fieldTyping'
import type { EditorReady } from '@/features/pages/editor/types'

const fromServer = Annotation.define<boolean>()

const theme = EditorView.theme({
  '&': { height: '100%', color: 'var(--color-fg)' },
  '&.cm-focused': { outline: 'none', boxShadow: 'inset 0 0 0 1px var(--color-focus)' },
  '.cm-scroller': { fontFamily: 'var(--font-mono)' },
  '.cm-content': { caretColor: 'var(--color-fg)' },
  '.cm-gutters': {
    color: 'var(--color-fg-subtle)',
    backgroundColor: 'var(--color-subtle)',
    borderRightColor: 'var(--color-border)',
  },
  '.cm-content ::selection': { backgroundColor: 'var(--color-selection)' },
})

const highlighting = syntaxHighlighting(
  HighlightStyle.define([
    { tag: [tags.tagName, tags.typeName, tags.keyword], color: 'var(--color-accent-text)' },
    { tag: [tags.attributeName, tags.propertyName], color: 'var(--color-info-text)' },
    { tag: [tags.string, tags.number, tags.bool], color: 'var(--color-success-text)' },
    { tag: [tags.comment, tags.meta], color: 'var(--color-fg-subtle)' },
  ]),
)

export default function SourceEditor({
  label,
  value,
  onChange,
  onReady,
}: {
  label: string
  value: string
  onChange: (source: string) => void
  onReady?: EditorReady
}) {
  const parent = useRef<HTMLDivElement>(null)
  const editor = useRef<EditorView>(null)
  const currentSource = useEffectEvent(() => value)
  const reportChange = useEffectEvent((source: string) => {
    if (source !== value) onChange(source)
  })

  useEffect(() => {
    const view = new EditorView({
      parent: parent.current!,
      state: EditorState.create({
        doc: currentSource(),
        extensions: [
          html(),
          theme,
          highlighting,
          lineNumbers(),
          bracketMatching(),
          history(),
          keymap.of([...defaultKeymap, ...historyKeymap]),
          EditorView.contentAttributes.of({ 'aria-label': label, spellcheck: 'false' }),
          EditorView.updateListener.of((update) => {
            if (
              update.transactions.some(
                (change) => change.docChanged && !change.annotation(fromServer),
              )
            ) {
              const [before, after] = [update.startState, update.state].map((s) => s.doc.toString())
              const typed = update.transactions.every((change) => change.isUserEvent('input.type'))
              noteTyping(update.view, before!, after!, typed)
              reportChange(after!)
            }
          }),
        ],
      }),
    })
    editor.current = view
    return () => view.destroy()
  }, [label])

  useEffect(() => {
    const view = editor.current
    if (view && !view.state.doc.eq(view.state.toText(value))) {
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: value },
        annotations: [Transaction.addToHistory.of(false), fromServer.of(true)],
      })
    }
  }, [value])

  useEffect(() => {
    if (!onReady) return
    const view = editor.current!
    let unregister: (() => void) | undefined
    let cancelled = false
    // Registers after a development effect replay, which would destroy a view given the typing.
    queueMicrotask(() => {
      if (cancelled) return
      unregister = onReady((typed, focus) => {
        view.dispatch({
          changes: { from: 0, insert: typed },
          selection: { anchor: typed.length },
          userEvent: 'input.type',
        })
        if (focus) view.focus()
      })
    })
    return () => {
      cancelled = true
      unregister?.()
    }
  }, [label, onReady])

  return <div ref={parent} className="h-96 min-w-0 text-sm lg:h-[min(65dvh,48rem)]" />
}
