import { AtSign, CalendarDays, HardDrive, Mail } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { SourceKind } from '@/components/ui/sources'
import { SOURCE_STYLES } from '@/components/ui/sources'
import { sourceInfo } from '@/features/memories/describe'

export interface ConnectorLook {
  icon: LucideIcon
  hue: SourceKind
  /** Sets --source for the glyph. */
  vars: string
}

const OWN: Record<string, { icon: LucideIcon; hue: SourceKind }> = {
  email: { icon: AtSign, hue: 'mail' },
  gmail: { icon: Mail, hue: 'mail' },
  google_calendar: { icon: CalendarDays, hue: 'generic' },
  google_drive: { icon: HardDrive, hue: 'drive' },
  imap: { icon: Mail, hue: 'mail' },
}

/** The glyph and hue of a connector, the same as on the items it imports. */
export function connectorLook(key: string): ConnectorLook {
  const { icon, hue } = OWN[key] ?? sourceInfo(key)
  return { icon, hue, vars: SOURCE_STYLES[hue].vars }
}

/**
 * The guidance written for each first-party connector, from its README: which
 * setting picks the variant of the steps, the pages of the source product to
 * open, and which secret signs the webhooks. Steps live in the locale files
 * under `guide.<connector>.<variant>`.
 */
export interface ConnectorGuide {
  /** The setting whose value picks the steps, such as the sign-in method. */
  variantField?: string
  variants: string[]
  /** Pages of the source product, by variant ("*" for every variant). */
  links: Record<string, string>
  /** The secret field the source signs its webhooks with. */
  webhookSecret?: string
  /** Who imports the most sensitive content: suggest a higher level. */
  sensitive?: boolean
  /** Fields that only matter for one variant, hidden for the others. */
  only?: Record<string, string>
}

const ATLASSIAN_TOKENS = 'https://id.atlassian.com/manage-profile/security/api-tokens'
const GOOGLE_CONSOLE = 'https://console.cloud.google.com'

// Settings and secrets that belong to one Google sign-in method.
const GOOGLE_ONLY = {
  impersonate: 'service_account',
  service_account_json: 'service_account',
  client_id: 'oauth',
  client_secret: 'oauth',
  refresh_token: 'oauth',
}

export const GUIDES: Record<string, ConnectorGuide> = {
  github: { variants: ['default'], links: {}, webhookSecret: 'webhook_secret' },
  jira: {
    variants: ['default'],
    links: { '*': ATLASSIAN_TOKENS },
    webhookSecret: 'webhook_secret',
  },
  confluence: {
    variants: ['default'],
    links: { '*': ATLASSIAN_TOKENS },
    webhookSecret: 'webhook_secret',
  },
  email: { variants: ['default'], links: {} },
  linear: { variants: ['default'], links: {}, webhookSecret: 'webhook_secret' },
  youtrack: { variants: ['default'], links: {} },
  slack: {
    variants: ['default'],
    links: { '*': 'https://api.slack.com/apps' },
    webhookSecret: 'signing_secret',
  },
  gmail: {
    only: GOOGLE_ONLY,
    variantField: 'auth',
    variants: ['oauth', 'service_account'],
    links: { oauth: 'https://developers.google.com/oauthplayground', '*': GOOGLE_CONSOLE },
  },
  google_calendar: {
    only: GOOGLE_ONLY,
    variantField: 'auth',
    variants: ['account', 'oauth', 'service_account'],
    links: {
      oauth: 'https://developers.google.com/oauthplayground',
      service_account: GOOGLE_CONSOLE,
    },
  },
  google_drive: {
    only: GOOGLE_ONLY,
    variantField: 'auth',
    variants: ['service_account', 'oauth'],
    links: { oauth: 'https://developers.google.com/oauthplayground', '*': GOOGLE_CONSOLE },
  },
  imap: { variants: ['default'], links: {} },
  transcripts: {
    variantField: 'provider',
    variants: ['fathom', 'fireflies', 'generic'],
    links: { fireflies: 'https://app.fireflies.ai/integrations/api/webhook' },
    webhookSecret: 'webhook_secret',
    sensitive: true,
  },
  webhook: { variants: ['default'], links: {}, webhookSecret: 'secret' },
}

export function guideOf(key: string): ConnectorGuide | undefined {
  return GUIDES[key]
}

/** The steps variant for the current settings. */
export function guideVariant(guide: ConnectorGuide, config: Record<string, unknown>): string {
  if (!guide.variantField) return guide.variants[0] ?? 'default'
  const value = config[guide.variantField]
  return typeof value === 'string' && guide.variants.includes(value)
    ? value
    : (guide.variants[0] ?? 'default')
}

export function guideLink(guide: ConnectorGuide, variant: string): string | undefined {
  return guide.links[variant] ?? guide.links['*']
}

/** Settings and secrets that do not apply to the variant chosen, such as the other sign-in method. */
export function irrelevantFields(connectorKey: string, config: Record<string, unknown>): string[] {
  const guide = GUIDES[connectorKey]
  if (!guide?.only) return []
  const variant = guideVariant(guide, config)
  return Object.entries(guide.only)
    .filter(([, only]) => only !== variant)
    .map(([field]) => field)
}
