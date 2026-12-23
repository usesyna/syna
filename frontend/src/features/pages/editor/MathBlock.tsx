/* A formula in LaTeX, drawn as MathML: the browser lays it out, with no fonts to load. */
import { createReactBlockSpec } from '@blocknote/react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Textarea } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { takeFresh } from './freshBlocks'

export const mathBlockSpec = createReactBlockSpec(
  { type: 'math', propSchema: { expression: { default: '' } }, content: 'none' },
  {
    render: function MathRender({ block, editor }) {
      return (
        <MathEditor
          blockId={block.id}
          expression={block.props.expression}
          editable={editor.isEditable}
          onChange={(expression) =>
            editor.updateBlock(block, { type: 'math', props: { expression } })
          }
        />
      )
    },
    toExternalHTML: ({ block }) => <pre>{block.props.expression}</pre>,
  },
)

/** The formula laid out; its source while the library loads or when it cannot be read. */
export function Formula({ expression, className }: { expression: string; className?: string }) {
  const [html, setHtml] = useState<string | null>(null)
  useEffect(() => {
    let current = true
    void import('katex').then(({ default: katex }) => {
      // The library escapes the source, and `trust` stays off: no links, no HTML of its own.
      const drawn = katex.renderToString(expression, {
        displayMode: true,
        output: 'mathml',
        throwOnError: false,
        strict: false,
        maxExpand: 200,
      })
      if (current) setHtml(drawn)
    })
    return () => {
      current = false
    }
  }, [expression])
  return html === null ? (
    <code className={className}>{expression}</code>
  ) : (
    <div
      className={cn('syna-math overflow-x-auto py-2 text-center text-lg', className)}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}

function MathEditor({
  blockId,
  expression,
  editable,
  onChange,
}: {
  blockId: string
  expression: string
  editable: boolean
  onChange: (expression: string) => void
}) {
  const { t } = useTranslation('pages')
  const [draft, setDraft] = useState<string | null>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const editing = draft !== null
  useEffect(() => {
    const timer = setTimeout(() => {
      if (takeFresh(blockId)) setDraft('')
    }, 0)
    return () => clearTimeout(timer)
  }, [blockId])
  useEffect(() => {
    if (editing) field.current?.focus()
  }, [editing])

  function close() {
    if (draft !== null && draft.trim() !== expression) onChange(draft.trim())
    setDraft(null)
  }

  if (draft !== null)
    return (
      <div
        contentEditable={false}
        className="w-full rounded-md border border-border bg-subtle p-2"
        onKeyDown={(event) => event.stopPropagation()}
      >
        {draft.trim() ? <Formula expression={draft} /> : null}
        <Textarea
          ref={field}
          rows={2}
          value={draft}
          aria-label={t('math.source')}
          placeholder="\\frac{a}{b}"
          spellCheck={false}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={close}
          onKeyDown={(event) => {
            if (event.key === 'Escape' || (event.key === 'Enter' && !event.shiftKey)) {
              event.preventDefault()
              close()
            }
          }}
          className="font-mono text-sm"
        />
        <p className="mt-1 px-1 text-xs text-fg-subtle">{t('math.help')}</p>
      </div>
    )
  if (!editable) return expression ? <Formula expression={expression} className="w-full" /> : null
  return (
    <button
      type="button"
      contentEditable={false}
      aria-label={t('math.edit')}
      onClick={() => setDraft(expression)}
      className="w-full cursor-pointer rounded-md hover:bg-subtle"
    >
      {expression ? (
        <Formula expression={expression} />
      ) : (
        <span className="block py-3 text-sm text-fg-subtle">{t('math.empty')}</span>
      )}
    </button>
  )
}
