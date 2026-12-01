import { createReactBlockSpec } from '@blocknote/react'
import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import {
  CALLOUT_COLOR_KEYS,
  CALLOUT_COLORS,
  CALLOUT_ICON_KEYS,
  CALLOUT_ICONS,
  CALLOUT_TONES,
  calloutLook,
} from '../calloutLook'
import type { CalloutColor, CalloutIcon, CalloutTone } from '../calloutLook'

export { CALLOUT_TONES }
export type { CalloutTone }

const choice = 'flex size-7 items-center justify-center rounded-xs enabled:cursor-pointer'
// The chosen option reads in both themes: the secondary colour, not a faint grey.
const chosen = 'bg-secondary-soft text-secondary-text ring-1 ring-secondary-text ring-inset'

/** One thing in a page that must not be skimmed past: a note, a decision or a warning. */
export const calloutBlock = createReactBlockSpec(
  {
    type: 'callout',
    propSchema: {
      tone: { default: 'note' as CalloutTone, values: CALLOUT_TONES },
      // Empty follows the tone.
      icon: { default: '' as '' | CalloutIcon, values: ['', ...CALLOUT_ICON_KEYS] as const },
      color: { default: '' as '' | CalloutColor, values: ['', ...CALLOUT_COLOR_KEYS] as const },
    },
    content: 'inline',
  },
  {
    render: ({ block, editor, contentRef }) => (
      <CalloutView
        props={block.props}
        editable={editor.isEditable}
        onChange={(props) => editor.updateBlock(block, { type: 'callout', props })}
        contentRef={contentRef}
      />
    ),
  },
)

type CalloutProps = {
  tone?: CalloutTone
  icon?: '' | CalloutIcon
  color?: '' | CalloutColor
}

/** The callout as it is drawn; the editor wires its props, its edits and its text. */
export function CalloutView({
  props,
  editable,
  onChange,
  contentRef,
}: {
  props: CalloutProps
  editable: boolean
  onChange: (props: CalloutProps) => void
  contentRef: React.Ref<HTMLParagraphElement>
}) {
  const { t } = useTranslation('pages')
  const { tone, icon, color } = props
  const look = calloutLook(props)
  const Icon = look.Icon
  const update = onChange
  const label = `${t('editor.calloutStyle')}: ${t(`editor.tones.${look.tone}`)}`
  return (
    <div
      style={look.box}
      className="syna-callout flex w-full items-start gap-2.5 rounded-md border py-3 pr-4 pl-3 leading-normal"
    >
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            contentEditable={false}
            disabled={!editable}
            aria-label={label}
            title={label}
            style={look.accent}
            className="mt-[0.25em] flex shrink-0 rounded-xs enabled:cursor-pointer enabled:hover:bg-muted"
          >
            <Icon aria-hidden />
          </button>
        </PopoverTrigger>
        <PopoverContent className="w-60 space-y-3" contentEditable={false}>
          <Group title={t('editor.calloutType')}>
            {CALLOUT_TONES.map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={tone === value}
                onClick={() => update({ tone: value })}
                className={cn(
                  'rounded-xs px-2 py-1 text-xs enabled:cursor-pointer',
                  tone === value ? cn(chosen, 'font-medium') : 'hover:bg-muted',
                )}
              >
                {t(`editor.tones.${value}`)}
              </button>
            ))}
          </Group>
          <Group title={t('editor.calloutIcon')}>
            <Choice
              label={t('editor.calloutDefault')}
              active={!icon}
              onClick={() => update({ icon: '' })}
            >
              <span className="text-xs">{t('editor.calloutAuto')}</span>
            </Choice>
            {CALLOUT_ICON_KEYS.map((key) => {
              const Glyph = CALLOUT_ICONS[key]
              return (
                <Choice
                  key={key}
                  label={t(`editor.icons.${key}`)}
                  active={icon === key}
                  onClick={() => update({ icon: key })}
                >
                  <Glyph aria-hidden />
                </Choice>
              )
            })}
          </Group>
          <Group title={t('editor.calloutColor')}>
            <Choice
              label={t('editor.calloutDefault')}
              active={!color}
              onClick={() => update({ color: '' })}
            >
              <span className="text-xs">{t('editor.calloutAuto')}</span>
            </Choice>
            {CALLOUT_COLOR_KEYS.map((key) => (
              <Choice
                key={key}
                label={t(`editor.colors.${key}`)}
                active={color === key}
                onClick={() => update({ color: key })}
              >
                {/* The soft fill of the callout, ringed in its text colour to tell hues apart in dark. */}
                <span
                  aria-hidden
                  style={{
                    background: CALLOUT_COLORS[key].soft,
                    borderColor: CALLOUT_COLORS[key].text,
                    color: CALLOUT_COLORS[key].text,
                  }}
                  className="flex size-5 items-center justify-center rounded-full border-2"
                >
                  {color === key && <Check className="size-3" />}
                </span>
              </Choice>
            ))}
          </Group>
        </PopoverContent>
      </Popover>
      <p ref={contentRef} className="min-w-0 flex-1" />
    </div>
  )
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="mb-1 text-xs text-fg-subtle">{title}</div>
      <div className="flex flex-wrap gap-0.5">{children}</div>
    </div>
  )
}

function Choice({
  label,
  active,
  onClick,
  children,
}: {
  label: string
  active: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={active}
      onClick={onClick}
      className={cn(choice, active ? chosen : 'hover:bg-muted')}
    >
      {children}
    </button>
  )
}
