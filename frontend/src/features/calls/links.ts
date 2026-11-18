/**
 * Call links as the screens handle them: what may be opened, where it leads, and the
 * same checks the server makes on a template and a list of hosts, to say what is wrong
 * while the admin types.
 */

export const JITSI_TEMPLATE = 'https://meet.jit.si/{room}'
const PLACEHOLDER = '{room}'
const TEMPLATE_MAX_LENGTH = 300
const HOST =
  /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/
const UNSAFE = /[\s<>"'`\\]/

/** Whitespace, control characters, quotes and angle brackets never belong in a link. */
function unsafe(text: string): boolean {
  return UNSAFE.test(text) || [...text].some((c) => c.charCodeAt(0) < 0x20 || c === '\u007f')
}

export type TemplateProblem = 'too_long' | 'unsafe' | 'not_https' | 'host' | 'room' | 'placeholder'

/** The link a "Join" opens: an https address, or nothing. */
export function safeCallHref(url: string): string | undefined {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' && !parsed.username && !parsed.password
      ? parsed.href
      : undefined
  } catch {
    return undefined
  }
}

/** Where a link leads, to show next to it. */
export function hostOf(url: string): string | null {
  try {
    return new URL(url).hostname.toLowerCase() || null
  } catch {
    return null
  }
}

export function validHost(host: string): boolean {
  return HOST.test(host)
}

/** What is wrong with a link template, or null (the server's own rules). */
export function templateProblem(template: string): TemplateProblem | null {
  if (template.length > TEMPLATE_MAX_LENGTH) return 'too_long'
  if (unsafe(template)) return 'unsafe'
  if (!/^https:\/\//i.test(template)) return 'not_https'
  const rest = template.slice('https://'.length)
  const authority = rest.split(/[/?#]/, 1)[0] ?? ''
  if (!authority || authority.includes('@') || authority.includes('{')) return 'host'
  const [name, port] = authority.toLowerCase().split(':') as [string, string | undefined]
  if (!validHost(name) || (port !== undefined && !/^\d{1,5}$/.test(port))) return 'host'
  const beforeFragment = rest.slice(authority.length).split('#', 1)[0] ?? ''
  if (template.split(PLACEHOLDER).length !== 2 || !beforeFragment.includes(PLACEHOLDER)) {
    return 'room'
  }
  if (/[{}]/.test(template.replace(PLACEHOLDER, ''))) return 'placeholder'
  return null
}

/** The host of a valid template, for the sentence saying where calls go. */
export function templateHost(template: string): string | null {
  return templateProblem(template) ? null : hostOf(template.replace(PLACEHOLDER, 'room'))
}

/** "zoom.us, Meet.Google.com" as the list the setting keeps. */
export function parseHosts(text: string): string[] {
  const hosts = text
    .split(/[\s,;]+/)
    .map((host) => host.trim().toLowerCase().replace(/\.$/, ''))
    .filter(Boolean)
  return [...new Set(hosts)]
}
