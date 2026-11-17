import { createReactBlockSpec } from '@blocknote/react'
import { FileText, Flag, TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

export const CALLOUT_TONES = ['note', 'decision', 'warning'] as const
export type CalloutTone = (typeof CALLOUT_TONES)[number]

// The same look as the Callout component of the design system.
const TONES: Record<CalloutTone, { box: string; accent: string; icon: typeof Flag }> = {
  note: { box: 'border-border bg-subtle', accent: 'text-fg-subtle', icon: FileText },
  decision: {
    box: 'border-transparent bg-secondary-soft',
    accent: 'text-secondary-text',
    icon: Flag,
  },
  warning: {
    box: 'border-transparent bg-warning-soft',
    accent: 'text-warning-text',
    icon: TriangleAlert,
  },
}

function nextTone(tone: CalloutTone): CalloutTone {
  return CALLOUT_TONES[(CALLOUT_TONES.indexOf(tone) + 1) % CALLOUT_TONES.length]!
}

/** One thing in a page that must not be skimmed past: a note, a decision or a warning. */
export const calloutBlock = createReactBlockSpec(
  {
    type: 'callout',
    propSchema: {
      tone: { default: 'note' as CalloutTone, values: CALLOUT_TONES },
    },
    content: 'inline',
  },
  {
    render: function CalloutRender({ block, editor, contentRef }) {
      const { t } = useTranslation('pages')
      const tone = block.props.tone
      const style = TONES[tone]
      const Icon = style.icon
      return (
        <div
          className={cn(
            'syna-callout flex w-full items-start gap-2.5 rounded-md border py-3 pr-4 pl-3 leading-normal',
            style.box,
          )}
        >
          <button
            type="button"
            contentEditable={false}
            disabled={!editor.isEditable}
            aria-label={t('editor.calloutTone', { tone: t(`editor.tones.${tone}`) })}
            title={t('editor.calloutTone', { tone: t(`editor.tones.${tone}`) })}
            onClick={() =>
              editor.updateBlock(block, { type: 'callout', props: { tone: nextTone(tone) } })
            }
            className={cn(
              'mt-[0.25em] flex shrink-0 rounded-xs enabled:cursor-pointer enabled:hover:bg-muted',
              style.accent,
            )}
          >
            <Icon aria-hidden />
          </button>
          <p ref={contentRef} className="min-w-0 flex-1" />
        </div>
      )
    },
  },
)
