import { EyeOff } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { Badge } from '@/components/ui/Badge'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { fullDate } from '@/features/pages/time'
import type { SkillUsage } from './api'
import { useSkillUsage } from './api'
import { SkillLoadError, usePersonName } from './parts'
import { useSkillScope } from './SkillLayout'

type Entry = SkillUsage['entries'][number]

/** `…/skills/:skillId/usage`: who has which version, who is behind, and what we cannot see. */
export function SkillUsagePage() {
  const { t } = useTranslation('skills')
  const { skill, project } = useSkillScope()
  const usage = useSkillUsage(skill.id)
  const admin = isAdminRole(project.role)

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="grid max-w-200 gap-8">
        {usage.isPending ? (
          <div aria-busy className="grid gap-3">
            <span className="sr-only">{t('usage.loading')}</span>
            <Skeleton className="h-5 w-3/4" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : usage.isError ? (
          <SkillLoadError
            skillId={skill.id}
            error={usage.error}
            onRetry={usage.refetch}
            className="px-0"
          />
        ) : (
          <UsageBody usage={usage.data} admin={admin} />
        )}
        <section aria-labelledby="usage-limits" className="grid gap-2 text-sm">
          <h2 id="usage-limits" className="flex items-center gap-2 font-semibold">
            <EyeOff aria-hidden className={`${iconSm} text-fg-subtle`} />
            {t('usage.limitsTitle')}
          </h2>
          <ul className="grid list-disc gap-1 pl-9 text-fg-muted">
            <li>{t('usage.limitsCode')}</li>
            <li>{t('usage.limitsMcp')}</li>
            <li>{t('usage.limitsZip')}</li>
            <li>{admin ? t('usage.limitsAdmin') : t('usage.limitsMember')}</li>
          </ul>
        </section>
      </div>
    </div>
  )
}

function UsageBody({ usage, admin }: { usage: SkillUsage; admin: boolean }) {
  const { t } = useTranslation('skills')
  const code = usage.entries.filter((entry) => entry.client === 'claude_code')
  const zips = usage.entries.filter((entry) => entry.client === 'claude_ai')
  const behind = code.filter((entry) => entry.behind)
  const people = new Set(code.map((entry) => entry.user.user_id)).size

  return (
    <>
      <section aria-labelledby="usage-code" className="grid gap-3">
        <h2 id="usage-code" className="font-display text-xl font-semibold tracking-heading">
          {t('usage.code')}
        </h2>
        <p className="max-w-(--measure) text-fg-muted">
          {usage.published_number === null
            ? t('usage.nothingPublished')
            : code.length === 0
              ? admin
                ? t('usage.noReports')
                : t('usage.noReportsMine')
              : t('usage.sentence', {
                  people,
                  count: code.length,
                  current: code.length - behind.length,
                  behind: behind.length,
                  number: usage.published_number,
                })}
        </p>
        {code.length ? <VersionBar entries={code} /> : null}
        {code.length ? <UsageRows entries={code} kind="code" /> : null}
      </section>
      <section aria-labelledby="usage-zip" className="grid gap-3">
        <h2 id="usage-zip" className="font-display text-xl font-semibold tracking-heading">
          {t('usage.zip')}
        </h2>
        <p className="max-w-(--measure) text-fg-muted">
          {/* One row per person: a new download replaces their last one. */}
          {zips.length === 0
            ? admin
              ? t('usage.noZips')
              : t('usage.noZipsMine')
            : admin
              ? t('usage.zipSentence', {
                  count: new Set(zips.map((entry) => entry.user.user_id)).size,
                })
              : t('usage.zipSentenceMine')}
        </p>
        {zips.length ? <UsageRows entries={zips} kind="zip" /> : null}
      </section>
    </>
  )
}

/** A thin bar of who has which version: no dashboard, one line. */
function VersionBar({ entries }: { entries: Entry[] }) {
  const { t } = useTranslation('skills')
  const counts = new Map<string, { label: string; count: number; behind: boolean }>()
  for (const entry of entries) {
    const key = entry.version_number === null ? 'unknown' : String(entry.version_number)
    const label =
      entry.version_number === null
        ? t('usage.unknownVersion')
        : t('state.version', { number: entry.version_number })
    const current = counts.get(key) ?? { label, count: 0, behind: entry.behind }
    counts.set(key, { ...current, count: current.count + 1 })
  }
  const groups = [...counts.values()].sort((a, b) => Number(a.behind) - Number(b.behind))
  return (
    <div className="grid gap-1.5">
      <div aria-hidden className="flex h-1.5 gap-0.5 overflow-hidden rounded-full">
        {groups.map((group) => (
          <span
            key={group.label}
            className={group.behind ? 'bg-warning' : 'bg-secondary'}
            style={{ flexGrow: group.count }}
          />
        ))}
      </div>
      <p className="flex flex-wrap gap-x-4 text-xs text-fg-subtle">
        {groups.map((group) => (
          <span key={group.label}>
            {t('usage.barLabel', { version: group.label, count: group.count })}
          </span>
        ))}
      </p>
    </div>
  )
}

function UsageRows({ entries, kind }: { entries: Entry[]; kind: 'code' | 'zip' }) {
  const { t, i18n } = useTranslation('skills')
  const name = usePersonName()
  const language = i18n.resolvedLanguage ?? 'en'
  const sorted = [...entries].sort(
    (a, b) => Number(b.behind) - Number(a.behind) || b.reported_at.localeCompare(a.reported_at),
  )
  return (
    <ul className="border-t border-border">
      {sorted.map((entry) => (
        <li
          key={`${entry.user.user_id}:${entry.installation_id}:${entry.client}`}
          className="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-border py-2.5 text-sm"
        >
          <span className="min-w-0 flex-1 basis-40 font-semibold">{name(entry.user)}</span>
          {kind === 'code' && entry.installation_id ? (
            <code className="font-mono text-xs text-fg-subtle" title={entry.installation_id}>
              {entry.installation_id.slice(0, 8)}
            </code>
          ) : null}
          <span className="tabular-nums">
            {entry.version_number === null
              ? t('usage.unknownVersion')
              : t('state.version', { number: entry.version_number })}
          </span>
          {entry.behind ? <Badge tone="warning">{t('usage.behind')}</Badge> : null}
          <span className="text-xs text-fg-subtle">
            {t(kind === 'code' ? 'usage.synced' : 'usage.downloaded', {
              date: fullDate(entry.reported_at, language),
            })}
          </span>
        </li>
      ))}
    </ul>
  )
}
