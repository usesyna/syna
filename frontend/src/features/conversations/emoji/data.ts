import { useQuery } from '@tanstack/react-query'
import { useContext, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { customEntries, useCustomEmojiList } from './custom'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'

/*
 * Emoji for reactions and for `:name` in the composer. The standard set comes
 * from emojibase-data (MIT), loaded on first use in the language of the
 * interface. An entry's `value` is what a reaction stores: the Unicode emoji,
 * or `:name:` for a custom emoji (backend messaging/models.py), so a custom
 * set only has to add a section with entries that carry an `image`.
 */

export interface EmojiEntry {
  /** What is sent: the emoji itself, or `:name:` for a custom one. */
  value: string
  /** A name in the language of the interface. */
  label: string
  /** Typed after a colon: `thumbsup`, `+1`. */
  shortcodes: string[]
  keywords: string[]
  /** Custom emoji only: the picture to draw instead of text. */
  image?: string
}

export interface EmojiSection {
  id: string
  label: string
  entries: EmojiEntry[]
}

interface CompactEmoji {
  hexcode: string
  label: string
  unicode: string
  group?: number
  order?: number
  tags?: string[]
}

// The groups of the standard set, in emojibase order; "component" (2) holds skin tones only.
const GROUPS = [
  'smileys',
  'people',
  'component',
  'nature',
  'food',
  'travel',
  'activities',
  'objects',
  'symbols',
  'flags',
] as const

export type GroupId = (typeof GROUPS)[number]

/** Offered first, before anything is used: agreement, thanks, attention, done. */
export const QUICK_REACTIONS = ['\u{1F44D}️', '❤️', '\u{1F602}', '\u{1F389}', '\u{1F440}', '✅️']

async function loadStandard(language: 'en' | 'it'): Promise<EmojiSection[]> {
  const [names, shortcodes] = await Promise.all([
    language === 'it'
      ? import('emojibase-data/it/compact.json')
      : import('emojibase-data/en/compact.json'),
    import('emojibase-data/en/shortcodes/github.json'),
  ])
  const codes = shortcodes.default as Record<string, string | string[]>
  const sections = new Map<number, EmojiEntry[]>()
  for (const emoji of names.default as CompactEmoji[]) {
    if (emoji.group === undefined || emoji.group === 2) continue
    const code = codes[emoji.hexcode]
    const entry: EmojiEntry = {
      value: emoji.unicode,
      label: emoji.label,
      shortcodes: code ? (Array.isArray(code) ? code : [code]) : [],
      keywords: emoji.tags ?? [],
    }
    sections.set(emoji.group, [...(sections.get(emoji.group) ?? []), entry])
  }
  return [...sections].map(([group, entries]) => ({
    id: GROUPS[group] ?? `group-${group}`,
    label: GROUPS[group] ?? '',
    entries,
  }))
}

/** The sections of the picker: the workspace's custom emoji first, then the standard set by group. */
/** `standardOnly`: without the custom emoji of the workspace (a status, which follows the
 * person across workspaces). */
export function useEmojiSections({ standardOnly = false }: { standardOnly?: boolean } = {}) {
  const { i18n } = useTranslation()
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const workspaceId = useContext(ShellPageContext)?.workspace.id
  const standard = useQuery({
    queryKey: ['emoji', language],
    queryFn: () => loadStandard(language),
    staleTime: Infinity,
    gcTime: Infinity,
  })
  const custom = useCustomEmojiList(standardOnly ? undefined : workspaceId)
  const data = useMemo(() => {
    if (!standard.data) return undefined
    const entries = standardOnly ? [] : customEntries(custom.data ?? [])
    return entries.length ? [{ id: 'custom', label: '', entries }, ...standard.data] : standard.data
  }, [standard.data, custom.data, standardOnly])
  return { data, isPending: standard.isPending }
}

function score(entry: EmojiEntry, query: string): number {
  if (entry.shortcodes.some((code) => code === query)) return 0
  if (entry.shortcodes.some((code) => code.startsWith(query))) return 1
  const label = entry.label.toLowerCase()
  if (label.startsWith(query)) return 2
  if (label.split(/\s+/).some((word) => word.startsWith(query))) return 3
  if (entry.keywords.some((word) => word.toLowerCase().startsWith(query))) return 4
  return -1
}

/** The entries that match what is typed, best first. */
export function searchEmoji(sections: EmojiSection[], query: string, limit = 40): EmojiEntry[] {
  const text = query.trim().toLowerCase().replace(/^:/, '')
  if (!text) return []
  const found: [number, number, EmojiEntry][] = []
  let order = 0
  for (const section of sections) {
    for (const entry of section.entries) {
      const rank = score(entry, text)
      if (rank >= 0) found.push([rank, order, entry])
      order += 1
    }
  }
  return found
    .sort((a, b) => a[0] - b[0] || a[1] - b[1])
    .slice(0, limit)
    .map(([, , entry]) => entry)
}

// --- Recently used ----------------------------------------------------------

const RECENT_KEY = 'syna.emoji.recent'
const RECENT_MAX = 18

/** `key`: another list of its own, such as the icons given to pages. */
export function recentEmoji(key = RECENT_KEY): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(key) ?? '[]') as unknown
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

/** The reactions at hand on a message: what the person used last, then the usual ones. */
export function quickReactions(count = 3): string[] {
  return [...new Set([...recentEmoji(), ...QUICK_REACTIONS])].slice(0, count)
}

export function rememberEmoji(value: string, key = RECENT_KEY): void {
  try {
    const next = [value, ...recentEmoji(key).filter((item) => item !== value)].slice(0, RECENT_MAX)
    localStorage.setItem(key, JSON.stringify(next))
  } catch {
    // storage unavailable
  }
}

const EMOJI_ONLY =
  /^(?:\p{RI}{2}|\p{Extended_Pictographic}[\p{EMod}\u{FE0F}]*(?:\u{200D}\p{Extended_Pictographic}[\p{EMod}\u{FE0F}]*)*|\s)+$/u

/** A message of a few emoji and nothing else, drawn larger. `custom`: the `:name:` of the workspace. */
export function isEmojiOnly(body: string, custom: ReadonlyMap<string, unknown>): boolean {
  const text = body.trim()
  if (!text || text.length > 80) return false
  const rest = text.replace(/:[a-z0-9_+-]+:/g, (name) => (custom.has(name) ? ' ' : name)).trim()
  return !rest || EMOJI_ONLY.test(rest)
}
