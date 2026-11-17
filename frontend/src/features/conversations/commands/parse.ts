/*
 * Slash commands, the pure part. A command is typed at the very start of the
 * composer: `/name arguments`. The name follows the rule of the backend
 * (lowercase letters, digits, `_` and `-`, up to 32), and what does not fit it
 * is just a message that happens to start with a slash.
 */

export interface CommandInfo {
  name: string
  description: string
  /** What follows the name, such as "<text>". Empty when it takes nothing. */
  hint: string
  /** Built in, or offered by a bot of the conversation. */
  source: 'builtin' | 'bot'
  botName?: string
  botAvatar?: string
}

const NAME = '[a-z0-9][a-z0-9_-]{0,31}'
const INVOCATION = new RegExp(`^/(${NAME})(?:\\s+([\\s\\S]*))?$`)
const TYPING = new RegExp(`^/(${NAME}|)$`)

/** `/remind me at 5` is the command `remind` with the arguments `me at 5`; a plain message is null. */
export function parseCommand(text: string): { name: string; args: string } | null {
  const found = INVOCATION.exec(text.trim())
  if (!found) return null
  return { name: found[1]!, args: (found[2] ?? '').trim() }
}

/**
 * What has been typed of a command name while the composer holds nothing else:
 * "/" gives "", "/re" gives "re", and anything with a space or a second word gives null.
 */
export function slashQuery(composerText: string): string | null {
  const found = TYPING.exec(composerText)
  return found ? found[1]! : null
}

/** The commands that fit what was typed: names that start with it first, then names that contain it. */
export function matchCommands(list: CommandInfo[], query: string, limit = 8): CommandInfo[] {
  const text = query.trim().toLowerCase()
  const starts = list.filter((command) => command.name.startsWith(text))
  const contains = list.filter(
    (command) => !command.name.startsWith(text) && command.name.includes(text),
  )
  return [...starts, ...contains].slice(0, limit)
}

/** Built-in commands win over a bot's command of the same name. */
export function mergeCommands(builtin: CommandInfo[], fromBots: CommandInfo[]): CommandInfo[] {
  const taken = new Set(builtin.map((command) => command.name))
  const seen = new Set<string>()
  const bots = fromBots.filter((command) => {
    if (taken.has(command.name) || seen.has(command.name)) return false
    seen.add(command.name)
    return true
  })
  return [...builtin, ...bots].sort((a, b) => a.name.localeCompare(b.name))
}

// Written for Markdown, which reads a backslash before an underscore as an escape: it shows as ¯\_(ツ)_/¯.
export const SHRUG = '¯\\\\\\_(ツ)_/¯'

/** `/shrug` alone, or after some text. */
export function withShrug(args: string): string {
  return args ? `${args} ${SHRUG}` : SHRUG
}
