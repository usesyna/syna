import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useLevels, useProjects, useWorkspaces } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useConfirmed } from '@/features/account/confirmation'
import { EXPIRY_CHOICES, expiryFrom, tokenKeys } from '@/features/account/tokens'
import type { ExpiryChoice } from '@/features/account/tokens'
import { Segments } from '@/features/people/Segments'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useWhere } from './reach'

export type CreatedKey = Schemas['TokenCreated']

const ALL = 'all'

/** On a phone the text fields and the checks are as tall as a finger needs. */
const tall = 'max-[760px]:h-11'
const tallCheck = 'max-[760px]:min-h-11'

/** A key being decided: what it may do, where, how far and until when. */
export function useKeyDraft(start: { name?: string; workspaceId?: string } = {}) {
  const { t } = useTranslation('settings')
  const { t: common } = useTranslation()
  const where = useWhere()
  const workspaces = useWorkspaces()
  const [name, setName] = useState(start.name ?? '')
  const [write, setWrite] = useState(false)
  const [workspaceId, setWorkspaceId] = useState(start.workspaceId ?? ALL)
  const [some, setSome] = useState(false)
  const [projectIds, setProjectIds] = useState<string[]>([])
  const [rank, setRank] = useState<number | null>(null)
  const [conversations, setConversations] = useState(false)
  const [expiry, setExpiry] = useState<ExpiryChoice>('90')
  /** What is missing is said only once the person has tried to go on. */
  const [told, setTold] = useState(false)

  const workspace = workspaces.find((item) => item.id === workspaceId)
  const projects = useProjects(workspace?.id)
  const levels = useLevels(workspace?.kind === 'company' ? workspace.id : undefined)
  const allowed = (levels.data ?? [])
    .filter((level) => workspace && level.rank <= workspace.clearance_rank)
    .sort((a, b) => a.rank - b.rank)
  const top = allowed.at(-1)
  const level = allowed.find((item) => item.rank === rank) ?? top
  const limited = Boolean(workspace) && some
  const place = where({
    workspace: workspace ?? null,
    projects: limited
      ? (projects.data ?? [])
          .filter((project) => projectIds.includes(project.id))
          .map((project) => project.name)
      : null,
    level: level && level !== top ? levelName(level, common) : undefined,
  })
  const reaches = !limited || projectIds.length > 0

  return {
    name,
    setName,
    write,
    setWrite,
    workspaceId,
    chooseWorkspace: (id: string) => {
      setWorkspaceId(id)
      setSome(false)
      setProjectIds([])
      setRank(null)
    },
    some,
    setSome,
    projectIds,
    setProjectIds,
    projects,
    levels,
    allowed,
    level,
    chooseLevel: (next: number) => setRank(next === top?.rank ? null : next),
    conversations,
    setConversations,
    expiry,
    setExpiry,
    told,
    setTold,
    reaches,
    place,
    /** "Reads in Acme", for the first step of a connection. */
    sentence: t(write ? 'youApps.reach.write' : 'youApps.reach.read', { where: place }),
    body: (): Schemas['TokenCreate'] => ({
      name: name.trim(),
      workspace_id: workspace?.id ?? null,
      read_only: !write,
      include_conversations: conversations,
      project_ids: limited ? projectIds : null,
      max_level_rank: workspace ? rank : null,
      expires_at: expiryFrom(expiry),
    }),
  }
}

export type KeyDraft = ReturnType<typeof useKeyDraft>

export function useCreateKey(onCreated: (key: CreatedKey) => void) {
  const queryClient = useQueryClient()
  const confirmed = useConfirmed()
  return useMutation({
    // The server may ask for a fresh code first: the same request is sent again afterwards.
    mutationFn: (body: Schemas['TokenCreate']) =>
      confirmed(() => unwrap(api.POST('/api/v1/auth/tokens', { body }))),
    onSuccess: async (key) => {
      onCreated(key)
      await queryClient.invalidateQueries({ queryKey: tokenKeys.all })
    },
  })
}

export function KeyName({ draft, autoFocus }: { draft: KeyDraft; autoFocus?: boolean }) {
  const { t } = useTranslation('settings')
  return (
    <FormField
      label={t('youApps.key.name')}
      error={draft.told && !draft.name.trim() ? t('youApps.key.nameMissing') : undefined}
    >
      <Input
        autoFocus={autoFocus}
        autoComplete="off"
        maxLength={120}
        className={tall}
        placeholder={t('youApps.key.nameExample')}
        value={draft.name}
        onChange={(event) => draft.setName(event.target.value)}
      />
    </FormField>
  )
}

function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid justify-items-start gap-1.5">
      {/* The control below carries the same name for screen readers. */}
      <span aria-hidden className="text-sm font-semibold text-fg">
        {label}
      </span>
      {children}
    </div>
  )
}

/** The fields of a key, in the dialog of a key made by hand and while connecting an app. */
export function KeyFields({ draft }: { draft: KeyDraft }) {
  const { t } = useTranslation('settings')
  const { t: common } = useTranslation()
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const projects = draft.projects.data ?? []
  const failed = [draft.projects, draft.levels].find((query) => query.isError)
  return (
    <>
      <Group label={t('youApps.key.can')}>
        <Segments
          label={t('youApps.key.can')}
          value={draft.write ? 'write' : 'read'}
          onChoose={(next) => draft.setWrite(next === 'write')}
          options={[
            { value: 'read', label: t('youApps.key.read') },
            { value: 'write', label: t('youApps.key.write') },
          ]}
        />
      </Group>
      <FormField label={t('youApps.key.workspace')}>
        <Select
          className="max-[760px]:[&_select]:h-11"
          value={draft.workspaceId}
          onChange={(event) => draft.chooseWorkspace(event.target.value)}
        >
          <option value={ALL}>{t('youApps.key.everywhere')}</option>
          {workspaces.map((item) => (
            <option key={item.id} value={item.id}>
              {item.kind === 'personal' ? t('youApps.key.personal') : label(item)}
            </option>
          ))}
        </Select>
      </FormField>
      {failed ? (
        <LoadError
          error={failed.error}
          onRetry={() => void failed.refetch()}
          className="p-0 sm:p-0"
        />
      ) : null}
      {projects.length > 1 ? (
        <Group label={t('youApps.key.projects')}>
          <Segments
            label={t('youApps.key.projects')}
            value={draft.some ? 'some' : 'all'}
            onChoose={(next) => draft.setSome(next === 'some')}
            options={[
              { value: 'all', label: t('youApps.key.allProjects') },
              { value: 'some', label: t('youApps.key.someProjects') },
            ]}
          />
          {draft.some ? (
            <div
              role="group"
              aria-label={t('youApps.key.projects')}
              className="grid w-full gap-x-4 gap-y-2 pt-1 min-[561px]:grid-cols-2"
            >
              {projects.map((project) => (
                <Checkbox
                  key={project.id}
                  className={tallCheck}
                  label={<span className="min-w-0 wrap-anywhere">{project.name}</span>}
                  checked={draft.projectIds.includes(project.id)}
                  onCheckedChange={(checked) =>
                    draft.setProjectIds((current) =>
                      checked === true
                        ? [...current, project.id]
                        : current.filter((id) => id !== project.id),
                    )
                  }
                />
              ))}
            </div>
          ) : null}
        </Group>
      ) : null}
      {draft.allowed.length > 1 && draft.level ? (
        <Group label={t('youApps.key.level')}>
          <Segments
            label={t('youApps.key.level')}
            value={String(draft.level.rank)}
            onChoose={(next) => draft.chooseLevel(Number(next))}
            options={draft.allowed.map((level) => ({
              value: String(level.rank),
              label: levelName(level, common),
            }))}
          />
        </Group>
      ) : null}
      <Checkbox
        className={tallCheck}
        label={t('youApps.key.conversations')}
        checked={draft.conversations}
        onCheckedChange={(checked) => draft.setConversations(checked === true)}
      />
      <Group label={t('youApps.key.end')}>
        <Segments<ExpiryChoice>
          label={t('youApps.key.end')}
          value={draft.expiry}
          onChoose={draft.setExpiry}
          options={EXPIRY_CHOICES.map((choice) => ({
            value: choice,
            label: t(`youApps.key.ends.${choice}`),
          }))}
        />
      </Group>
    </>
  )
}

/** Said when the person goes on with "only some" projects and none picked. */
export function MissingProjects({ draft }: { draft: KeyDraft }) {
  const { t } = useTranslation('settings')
  if (!draft.told || draft.reaches) return null
  return (
    <p role="alert" className="text-sm text-danger-text">
      {t('youApps.key.pickProject')}
    </p>
  )
}

/** What the key will be able to do, always in sight while choosing. */
export function KeySummary({ draft }: { draft: KeyDraft }) {
  const { t, i18n } = useTranslation('settings')
  const { write, conversations } = draft
  const ends = expiryFrom(draft.expiry)
  const not = !write && !conversations ? 'notBoth' : !write ? 'notWrite' : 'notConversations'
  return (
    <div className="grid gap-1 border-t border-border px-5 py-3 text-sm text-fg-muted">
      <p className="font-semibold text-fg">
        {draft.reaches
          ? t(write ? 'youApps.reach.willWrite' : 'youApps.reach.willRead', { where: draft.place })
          : t('youApps.key.nothing')}
      </p>
      <MissingProjects draft={draft} />
      {write && conversations ? null : <p>{t(`youApps.key.${not}`)}</p>}
      <p>
        {ends
          ? t('youApps.key.stops', {
              date: new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
                new Date(ends),
              ),
            })
          : t('youApps.key.never')}
      </p>
    </div>
  )
}
