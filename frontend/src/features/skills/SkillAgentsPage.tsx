import {
  Download,
  HardDriveDownload,
  MessageSquareText,
  SquareTerminal,
  Upload,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { hasCapability, useInstance } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { shortDate } from '@/features/pages/time'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { SkillSummary } from './api'
import { fetchSkillVersion, reportZipDownload, useSkills } from './api'
import { ProjectSkillsRefused, refused, saveBlob, useSkillError } from './parts'
import { skillPaths } from './paths'
import { portablePath, portableSegment, zipFiles } from './zip'

// The skills extension first, wherever a client supports it; then the fallbacks: the
// instructions as a prompt, files pinned by the sync client, a zip uploaded by hand.
type Client = 'code' | 'mcp' | 'sync' | 'zip'

const CLIENTS: { id: Client; icon: LucideIcon }[] = [
  { id: 'code', icon: SquareTerminal },
  { id: 'mcp', icon: MessageSquareText },
  { id: 'sync', icon: HardDriveDownload },
  { id: 'zip', icon: Upload },
]

/** The published version of a skill as a zip in the Agent Skills format, its folder named after it. */
export async function skillZip(skill: Pick<SkillSummary, 'id' | 'slug'>) {
  const versions = await unwrap(
    api.GET('/api/v1/skills/{skill_id}/versions', { params: { path: { skill_id: skill.id } } }),
  )
  const published = versions.find((version) => version.published)
  if (!published) return null
  const version = await fetchSkillVersion(published.id)
  // Suspended between the two reads: nothing is published to package.
  if (!version.published) return null
  // The folder is named as SKILL.md names the skill: an agent name Windows reads as a
  // device cannot be renamed here, only by a copy under another name, approved again.
  if (!portableSegment(version.slug)) throw new UnportableSkill('name')
  const root = version.slug
  const entries = [
    { path: `${root}/SKILL.md`, content: version.skill_md },
    ...version.files.map((file) => ({
      path: `${root}/${file.path}`,
      content: file.content,
      binary: file.binary,
    })),
  ]
  // Every path unpacks the same on every system, or there is no zip.
  if (!entries.every((entry) => portablePath(entry.path))) throw new UnportableSkill('file')
  return { blob: zipFiles(entries), version, name: `${root}.zip` }
}

/** A skill with a name or a path some systems cannot write: it is not packaged. */
export class UnportableSkill extends Error {
  constructor(readonly part: 'name' | 'file') {
    super(`unportable ${part}`)
  }
}

/** `p/:project/skills/agents`: how the published skills of a project reach each kind of agent. */
export function SkillAgentsPage() {
  const { t } = useTranslation('skills')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  useScopedTitle(
    { label: t('title'), href: skillPaths.list(workspace.slug, project.slug) },
    t('agents.title'),
  )
  const [params, setParams] = useSearchParams()
  const chosen = (params.get('client') as Client | null) ?? 'code'
  const client = CLIENTS.some((item) => item.id === chosen) ? chosen : 'code'

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-260">
        <h2 className="font-display text-xl leading-snug font-semibold tracking-heading">
          {t('agents.title')}
        </h2>
        <p className="mt-1 max-w-(--measure) text-fg-muted">{t('agents.lead')}</p>
        <div className="mt-6 grid gap-6 md:grid-cols-[17rem_minmax(0,1fr)]">
          <div role="group" aria-label={t('agents.clients')} className="grid content-start gap-1.5">
            {CLIENTS.map(({ id, icon: Icon }) => (
              <button
                key={id}
                type="button"
                aria-pressed={client === id}
                onClick={() => setParams({ client: id }, { replace: true })}
                className={cn(
                  'flex items-start gap-3 rounded-md border px-3 py-2.5 text-left focus-visible:shadow-focus focus-visible:outline-none',
                  client === id
                    ? 'border-[color-mix(in_srgb,var(--color-secondary-text)_25%,transparent)] bg-secondary-soft'
                    : 'border-transparent hover:bg-glass-hover',
                )}
              >
                <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
                <span className="grid gap-0.5">
                  <span className="text-sm font-semibold">{t(`agents.${id}.name`)}</span>
                  <span className="text-xs text-fg-subtle">{t(`agents.${id}.short`)}</span>
                </span>
              </button>
            ))}
          </div>
          <div className="min-w-0">
            {client === 'zip' ? <ZipPanel /> : <ConnectPanel client={client} />}
          </div>
        </div>
        <Comparison />
      </div>
    </div>
  )
}

function ConnectPanel({ client }: { client: Exclude<Client, 'zip'> }) {
  const { t } = useTranslation('skills')
  const workspace = useCurrentWorkspace()
  const agentsOn = hasCapability(useInstance().data, 'mcp')
  return (
    <section className="grid max-w-(--measure) gap-3 text-sm">
      <h3 className="font-display text-lg font-semibold">{t(`agents.${client}.title`)}</h3>
      <p className="text-fg-muted">{t(`agents.${client}.body`)}</p>
      <ol className="grid list-decimal gap-1.5 pl-5 text-fg-muted">
        <li>{t(`agents.${client}.step1`)}</li>
        <li>{t(`agents.${client}.step2`)}</li>
        <li>{t(`agents.${client}.step3`)}</li>
      </ol>
      <p className="text-fg-subtle">{t(`agents.${client}.note`)}</p>
      {agentsOn ? (
        <Button asChild variant="primary" className="justify-self-start">
          <Link to={paths.connectAgent(workspace.slug)}>{t('agents.connect')}</Link>
        </Button>
      ) : (
        <p className="text-fg-subtle">{t('agents.mcpOff')}</p>
      )}
    </section>
  )
}

function ZipPanel() {
  const { t, i18n } = useTranslation('skills')
  const project = useProjectScope()!
  const skills = useSkills(project.id)
  const toast = useToast()
  const skillError = useSkillError()
  const [busy, setBusy] = useState<string | null>(null)
  if (refused(skills.error)) return <ProjectSkillsRefused />
  const published = (skills.data ?? []).filter(
    (skill) => skill.published_number && !skill.suspended,
  )
  const download = async (skill: SkillSummary) => {
    setBusy(skill.id)
    try {
      const zip = await skillZip(skill)
      if (!zip) {
        toast({ tone: 'error', title: t('agents.zipGone') })
        void skills.refetch()
        return
      }
      saveBlob(zip.blob, zip.name)
      // Only who downloaded which version is known: nothing says it is in use.
      await reportZipDownload(skill.id, zip.version.content_hash).catch(() => undefined)
    } catch (error) {
      toast({
        tone: 'error',
        title:
          error instanceof UnportableSkill
            ? error.part === 'name'
              ? t('agents.zipUnportableName')
              : t('agents.zipUnportable')
            : skillError(error),
      })
    } finally {
      setBusy(null)
    }
  }
  return (
    <section className="grid gap-4 text-sm">
      <div className="grid max-w-(--measure) gap-2">
        <h3 className="font-display text-lg font-semibold">{t('agents.zip.title')}</h3>
        <p className="text-fg-muted">{t('agents.zip.body')}</p>
        <ol className="grid list-decimal gap-1.5 pl-5 text-fg-muted">
          <li>{t('agents.zip.step1')}</li>
          <li>{t('agents.zip.step2')}</li>
          <li>{t('agents.zip.step3')}</li>
        </ol>
        <p className="text-fg-subtle">{t('agents.zip.note')}</p>
      </div>
      {skills.isPending ? (
        <Skeleton className="h-16 w-full" />
      ) : skills.isError ? (
        <LoadError error={skills.error} onRetry={skills.refetch} className="px-0" />
      ) : published.length === 0 ? (
        <p className="text-fg-subtle">{t('agents.zip.none')}</p>
      ) : (
        <ul aria-label={t('agents.zip.list')} className="border-t border-border">
          {published.map((skill) => (
            <li
              key={skill.id}
              className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border py-2.5"
            >
              <span className="min-w-0 flex-1 basis-48">
                <span className="block truncate font-semibold">{skill.name}</span>
                <span className="text-xs text-fg-subtle">
                  {t('agents.zip.version', {
                    number: skill.published_number,
                    date: skill.published_at
                      ? shortDate(skill.published_at, i18n.resolvedLanguage ?? 'en')
                      : '',
                  })}
                </span>
              </span>
              <Button size="sm" loading={busy === skill.id} onClick={() => void download(skill)}>
                <Download aria-hidden />
                {t('agents.zip.download')}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Comparison() {
  const { t } = useTranslation('skills')
  const rows = ['instructions', 'scripts', 'updates', 'usage'] as const
  return (
    <section aria-labelledby="agents-compare" className="mt-12">
      <h3 id="agents-compare" className="text-sm font-semibold">
        {t('agents.compare.title')}
      </h3>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-150 text-left text-sm">
          <thead className="text-xs text-fg-subtle">
            <tr className="border-b border-border">
              <th className="py-2 pr-4 font-semibold" />
              {CLIENTS.map(({ id }) => (
                <th key={id} scope="col" className="py-2 pr-4 font-semibold">
                  {t(`agents.${id}.name`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row} className="border-b border-border align-top">
                <th scope="row" className="py-2 pr-4 font-semibold">
                  {t(`agents.compare.${row}`)}
                </th>
                {CLIENTS.map(({ id }) => (
                  <td key={id} className="py-2 pr-4 text-fg-muted">
                    {t(`agents.compare.${id}.${row}`)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
