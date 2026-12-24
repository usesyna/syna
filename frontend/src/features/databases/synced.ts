import { useTranslation } from 'react-i18next'
import { sourceInfo } from '@/features/memories/describe'

const TYPES = [
  'issue',
  'pull_request',
  'release',
  'comment',
  'message',
  'document',
  'page',
  'file',
  'email',
  'event',
  'transcript',
] as const

/** The items of a source, in the plural; a type it invents is shown as it writes it. */
export function useItemTypeName(): (type: string) => string {
  const { t } = useTranslation('databases')
  return (type) => {
    const known = TYPES.find((item) => item === type)
    return known ? t(`synced.types.${known}`) : type.replaceAll('_', ' ')
  }
}

const SERVICES: Record<string, string> = { google_drive: 'Google Drive', gmail: 'Gmail' }

export function serviceName({ connector_key: key }: { connector_key: string }): string {
  return sourceInfo(key).brand ?? SERVICES[key] ?? key
}

/** "GitHub (Acme code)": the service, and the name people gave to the connection. */
export function sourceName(source: { connector_key: string; name: string | null }): string {
  const service = serviceName(source)
  return source.name && source.name !== service ? `${service} (${source.name})` : service
}
