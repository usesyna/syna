import {
  CircleCheck,
  CircleHelp,
  FileText,
  Flag,
  Info,
  Lightbulb,
  Star,
  TriangleAlert,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { CSSProperties } from 'react'

export const CALLOUT_TONES = ['note', 'decision', 'warning'] as const
export type CalloutTone = (typeof CALLOUT_TONES)[number]

/** The icons a callout can show; the same keys the backend keeps (pages/markdown.py). */
export const CALLOUT_ICONS = {
  note: FileText,
  flag: Flag,
  alert: TriangleAlert,
  idea: Lightbulb,
  info: Info,
  check: CircleCheck,
  star: Star,
  question: CircleHelp,
} satisfies Record<string, LucideIcon>
export type CalloutIcon = keyof typeof CALLOUT_ICONS
export const CALLOUT_ICON_KEYS = Object.keys(CALLOUT_ICONS) as CalloutIcon[]

/** The colours of the callout, each a soft and a text token of the design system. */
export const CALLOUT_COLORS = {
  gray: { soft: 'var(--color-subtle)', text: 'var(--color-fg-subtle)' },
  green: { soft: 'var(--color-success-soft)', text: 'var(--color-success-text)' },
  amber: { soft: 'var(--color-warning-soft)', text: 'var(--color-warning-text)' },
  red: { soft: 'var(--color-danger-soft)', text: 'var(--color-danger-text)' },
  blue: { soft: 'var(--color-info-soft)', text: 'var(--color-info-text)' },
  orange: { soft: 'var(--color-accent-soft)', text: 'var(--color-accent-text)' },
}
export type CalloutColor = keyof typeof CALLOUT_COLORS
export const CALLOUT_COLOR_KEYS = Object.keys(CALLOUT_COLORS) as CalloutColor[]

// A decision follows the secondary colour of the instance until a colour is chosen.
const DECISION = { soft: 'var(--color-secondary-soft)', text: 'var(--color-secondary-text)' }

// What a tone shows while the icon and the colour are not chosen.
const TONE_LOOK: Record<CalloutTone, { icon: CalloutIcon; color: CalloutColor }> = {
  note: { icon: 'note', color: 'gray' },
  decision: { icon: 'flag', color: 'green' },
  warning: { icon: 'alert', color: 'amber' },
}

function known<T extends string>(value: unknown, keys: readonly T[]): T | undefined {
  return keys.includes(value as T) ? (value as T) : undefined
}

/** The icon, the colour and the styles of a callout, from its tone and what was chosen. */
export function calloutLook(props: { tone?: unknown; icon?: unknown; color?: unknown }) {
  const tone = known(props.tone, CALLOUT_TONES) ?? 'note'
  const icon = known(props.icon, CALLOUT_ICON_KEYS) ?? TONE_LOOK[tone].icon
  const color = known(props.color, CALLOUT_COLOR_KEYS) ?? TONE_LOOK[tone].color
  const chosen = known(props.color, CALLOUT_COLOR_KEYS)
  const palette = !chosen && tone === 'decision' ? DECISION : CALLOUT_COLORS[color]
  const box: CSSProperties = {
    background: palette.soft,
    borderColor: color === 'gray' ? 'var(--color-border)' : 'transparent',
  }
  const accent: CSSProperties = { color: palette.text }
  return { tone, icon, color, Icon: CALLOUT_ICONS[icon], box, accent }
}
