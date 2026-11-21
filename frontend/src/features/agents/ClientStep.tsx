import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { CodeSnippet } from './CodeSnippet'
import { CLIENTS, TOKEN_PLACEHOLDER, headerFor, snippetFor } from './snippets'
import type { ClientId } from './snippets'

interface ClientStepProps {
  client: ClientId
  onClientChange: (client: ClientId) => void
  /** The address of the agent server of this instance. */
  url: string
  /** The secret, only while the person has just made it. */
  secret?: string
  fixed?: boolean
}

/** The exact command or file for each client, with the address of this instance filled in. */
export function ClientStep({ client, onClientChange, url, secret, fixed }: ClientStepProps) {
  const { t } = useTranslation('agents')
  if (fixed) return <ClientSetup id={client} url={url} secret={secret} />
  return (
    <Tabs value={client} onValueChange={(value) => onClientChange(value as ClientId)}>
      <TabsList aria-label={t('client.label')} className="overflow-x-auto">
        {CLIENTS.map((id) => (
          <TabsTrigger key={id} value={id}>
            {t(`client.names.${id}`)}
          </TabsTrigger>
        ))}
      </TabsList>
      {CLIENTS.map((id) => (
        <TabsContent key={id} value={id} className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <ClientSetup id={id} url={url} secret={secret} />
        </TabsContent>
      ))}
    </Tabs>
  )
}

function ClientSetup({ id, url, secret }: { id: ClientId; url: string; secret?: string }) {
  const { t } = useTranslation('agents')
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <p className="max-w-(--measure) text-sm text-fg-muted">{t(`client.where.${id}`)}</p>
      <CodeSnippet title={t(`client.file.${id}`)} code={snippetFor(id, url, secret)} />
      <p className="max-w-(--measure) text-sm text-fg-subtle">
        {secret
          ? t('client.withToken')
          : t('client.placeholder', { placeholder: TOKEN_PLACEHOLDER })}
      </p>
      {id === 'other' ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="grid gap-1.5">
            <span className="text-sm font-semibold">{t('client.address')}</span>
            <CopyField value={url} label={t('client.address')} />
          </div>
          <div className="grid gap-1.5">
            <span className="text-sm font-semibold">{t('client.header')}</span>
            <CopyField value={headerFor(secret)} label={t('client.header')} />
          </div>
        </div>
      ) : null}
    </div>
  )
}
