import { CircleHelp, ExternalLink, Radio } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { CopyField } from '@/components/CopyField'
import { Badge } from '@/components/ui/Badge'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { useSay } from './codes'
import { useDeliveries } from './api'
import type { Connection, Connector } from './api'
import { guideLink, guideOf, guideVariant } from './connectors'
import { fieldText } from './fieldText'
import { When, useNow } from './parts'

/** Text with `backticks` shown as code. */
export function Inline({ text }: { text: string }) {
  const parts = text.split('`')
  return (
    <>
      {parts.map((part, index) =>
        index % 2 ? (
          <code
            key={index}
            className="rounded-xs bg-muted px-1 py-px font-mono text-[0.9em] text-fg"
          >
            {part}
          </code>
        ) : (
          part
        ),
      )}
    </>
  )
}

function Steps({ steps }: { steps: string[] }) {
  return (
    <ol className="grid gap-2.5 text-sm leading-snug text-fg-muted">
      {steps.map((step, index) => (
        <li key={index} className="flex gap-2.5">
          <span
            aria-hidden
            className="grid size-5 shrink-0 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted tabular-nums"
          >
            {index + 1}
          </span>
          <span className="pt-px">
            <Inline text={step} />
          </span>
        </li>
      ))}
    </ol>
  )
}

/** Steps are lists in the locale files, which typed keys do not describe. */
function useSteps() {
  const { t } = useTranslation('sources')
  const lookup = t as unknown as (key: string, options: object) => unknown
  return (key: string) => stringList(lookup(key, { returnObjects: true, defaultValue: [] }))
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

/** "Where do I find this?": the steps to take in the source product, next to the form. */
export function Guide({
  connector,
  config,
  className,
}: {
  connector: Connector
  config: Record<string, unknown>
  className?: string
}) {
  const { t } = useTranslation('sources')
  const stepsOf = useSteps()
  const guide = guideOf(connector.key)
  if (!guide) return null
  const variant = guideVariant(guide, config)
  const steps = stepsOf(`guide.${connector.key}.${variant}`)
  if (steps.length === 0) return null
  const link = guideLink(guide, variant)
  return (
    <aside
      aria-labelledby="setup-guide"
      className={cn(
        'grid content-start gap-3 rounded-md border border-border bg-subtle p-4',
        className,
      )}
    >
      <h3 id="setup-guide" className="flex items-center gap-2 text-sm font-semibold text-fg">
        <CircleHelp aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        {t('guide.title')}
      </h3>
      <Steps steps={steps} />
      {link ? (
        <a
          href={link}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 text-sm font-semibold text-secondary-text underline-offset-2 hover:underline"
        >
          {t('guide.open', { product: new URL(link).hostname })}
          <ExternalLink aria-hidden className={iconSm} />
        </a>
      ) : null}
    </aside>
  )
}

/**
 * Everything needed to point the source at Syna: the address to copy, which
 * secret signs the requests, the steps in the source, and the last request
 * received, updating on its own.
 */
export function WebhookHelper({
  connection,
  connector,
  heading,
}: {
  connection: Connection
  connector: Connector
  heading?: ReactNode
}) {
  const { t, i18n } = useTranslation('sources')
  const say = useSay()
  const now = useNow(10_000)
  const deliveries = useDeliveries(connection.id, 4000)
  const guide = guideOf(connector.key)
  const variant = guide ? guideVariant(guide, connection.config) : 'default'
  const stepsOf = useSteps()
  const variantSteps = stepsOf(`guide.${connector.key}.webhook_${variant}`)
  const steps = variantSteps.length ? variantSteps : stepsOf(`guide.${connector.key}.webhook`)
  const secretName = guide?.webhookSecret
  const secretField = connector.secret_fields.find((field) => field.name === secretName)
  const secretTitle = secretField
    ? fieldText(i18n.language, connector.key, { kind: 'secrets' }, secretField.name, {
        title: secretField.title,
        help: secretField.description,
      }).title
    : undefined
  const secretSet = secretName ? Boolean(connection.secrets[secretName]) : false
  const last = deliveries.data?.[0]
  if (!connection.webhook_url) return null
  return (
    <section aria-labelledby="webhook-helper" className="grid gap-4">
      <h3
        id="webhook-helper"
        className="flex items-center gap-2 font-display text-lg font-semibold tracking-heading"
      >
        <Radio aria-hidden className="text-fg-subtle" />
        {heading ?? t('webhook.title')}
      </h3>
      <p className="-mt-2 max-w-(--measure) text-sm text-fg-muted">
        {t(hasPull(connector) ? 'webhook.leadOptional' : 'webhook.lead')}
      </p>
      <div className="grid gap-1.5">
        <span className="text-sm font-semibold">{t('webhook.url')}</span>
        <CopyField value={connection.webhook_url} label={t('webhook.url')} />
      </div>
      {secretTitle ? (
        <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          <span>{t('webhook.secret', { secret: secretTitle })}</span>
          {secretSet ? (
            <Badge tone="success">{t('secrets.set')}</Badge>
          ) : (
            <Badge tone="warning">{t('secrets.notSet')}</Badge>
          )}
        </p>
      ) : null}
      {secretTitle && !secretSet ? (
        <p className="text-sm text-warning-text">
          {t('webhook.secretMissing', { secret: secretTitle })}
        </p>
      ) : null}
      {steps.length ? <Steps steps={steps} /> : null}
      <p
        aria-live="polite"
        className="flex flex-wrap items-center gap-2 border-t border-border pt-3 text-sm text-fg-muted"
      >
        <span
          aria-hidden
          className={cn(
            'size-2 rounded-full',
            !last
              ? 'bg-fg-disabled motion-safe:animate-pulse'
              : last.status === 'rejected'
                ? 'bg-danger'
                : 'bg-success',
          )}
        />
        {last ? (
          <>
            <span>
              {t('webhook.lastEvent')} <When value={last.received_at} now={now} />
            </span>
            <span className={last.status === 'rejected' ? 'text-danger-text' : 'text-fg-subtle'}>
              {t(`deliveries.status.${last.status}`)}
            </span>
          </>
        ) : (
          <span>{t('webhook.waiting')}</span>
        )}
      </p>
      {last?.status === 'rejected' && last.message ? (
        <p className="-mt-2 text-sm text-danger-text">
          {say(last.message_code, last.message_params, last.message)}
        </p>
      ) : null}
    </section>
  )
}

function hasPull(connector: Connector) {
  return connector.capabilities.includes('pull')
}
