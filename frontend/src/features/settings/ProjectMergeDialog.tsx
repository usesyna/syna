import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, projectQuery, queryKeys, useProjectNames, useWorkspaces } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { GainedRows } from '@/components/AudienceGain'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTrigger,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'

const countKeys = [
  'pages',
  'databases',
  'whiteboards',
  'memory_items',
  'connections',
  'automations',
  'forms',
  'sites',
] as const

const errors = {
  'trash.name_mismatch': 'nameMismatch',
  'project.merge_new_workspace': 'workspace',
  'project.merge_self': 'self',
  'project.merge_site': 'site',
  'project.merge_ingest': 'ingest',
  'project.merge_questions': 'questions',
  'project.merge_personal_connections': 'personalConnections',
  'project.merge_claude_database': 'claudeDatabase',
  'project.merge_claude_receipts': 'claudeReceipts',
  'project.merge_busy': 'busy',
  'page.tree_forbidden': 'tree',
} as const

export function ProjectMergeAction({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const [open, setOpen] = useState(false)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>{t('merge.action')}</Button>
      </DialogTrigger>
      {open && <ProjectMergeDialog project={project} />}
    </Dialog>
  )
}

function ProjectMergeDialog({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [targetId, setTargetId] = useState('')
  const [name, setName] = useState('')
  const workspaces = useWorkspaces().filter(
    (item) => isAdminRole(item.role) && (item.id !== workspace.id || workspace.role === 'owner'),
  )
  const projectNames = useProjectNames()
  const projects = useQueries({
    queries: workspaces.map((item) => ({ ...projectQuery(item.id), select: projectNames })),
  })
  const groups = workspaces.map((item, index) => {
    const choices = (projects[index]?.data ?? [])
      .filter(
        (candidate) =>
          candidate.workspace_id === item.id &&
          candidate.id !== project.id &&
          isAdminRole(candidate.role),
      )
      .map((candidate) => ({
        key: candidate.id,
        label: candidate.name,
        workspace: item,
        destination: { target_project_id: candidate.id } as Omit<
          Schemas['ProjectMergeInput'],
          'confirm_name'
        >,
      }))
    if (item.id !== workspace.id) {
      choices.push({
        key: `new:${item.id}`,
        label: t('merge.asNew', { workspace: item.name }),
        workspace: item,
        destination: { target_workspace_id: item.id },
      })
    }
    return { workspace: item, choices }
  })
  const targets = groups.flatMap((group) => group.choices)
  const target = targets.find((item) => item.key === targetId)
  const asNew = Boolean(target?.destination.target_workspace_id)
  const loadingProjects = projects.some((query) => query.isPending)
  const path = { project_id: project.id }
  const preview = useQuery({
    queryKey: ['project-merge-preview', project.id, targetId],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/merge-into/preview', {
          params: { path, query: target?.destination ?? {} },
          signal,
        }),
      ),
    enabled: target !== undefined,
    retry: false,
  })
  const merge = useMutation({
    mutationFn: (destination: (typeof targets)[number]) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/merge-into', {
          params: { path },
          body: { ...destination.destination, confirm_name: name },
        }),
      ),
    onSuccess: async (result, destination) => {
      if (!result.container_page_id) {
        await queryClient.invalidateQueries({
          queryKey: queryKeys.projects(destination.workspace.id),
        })
      }
      const { slug } = destination.workspace
      void navigate(
        result.container_page_id
          ? pagePaths.page(slug, result.target_project_slug, result.container_page_id)
          : paths.project(slug, result.target_project_slug),
        { replace: true },
      )
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] !== 'project-merge-preview',
      })
    },
  })
  const pending = merge.isPending
  const error = merge.error ?? preview.error ?? projects.find((query) => query.error)?.error
  const apiError = isApiError(error) ? error : undefined
  const commitBlockers = apiError?.params?.blockers
  const blockers = Array.isArray(commitBlockers)
    ? (commitBlockers as Schemas['Blocker'][])
    : (preview.data?.blockers ?? [])
  const canMerge =
    target &&
    preview.isSuccess &&
    !preview.isFetching &&
    blockers.length === 0 &&
    name === preview.data.source_name
  const code = apiError?.code ? errors[apiError.code as keyof typeof errors] : undefined
  const { count, kind, level_rank: level } = apiError?.params ?? {}
  const translation =
    code === 'claudeDatabase' && (kind === 'diary' || kind === 'tasks')
      ? (`claudeDatabase_${kind}` as const)
      : code
  const number = new Intl.NumberFormat(i18n.language)

  function submit(event: FormEvent) {
    event.preventDefault()
    if (canMerge && !pending) merge.mutate(target)
  }

  return (
    <DialogContent
      onEscapeKeyDown={(event) => pending && event.preventDefault()}
      onInteractOutside={(event) => pending && event.preventDefault()}
    >
      <form onSubmit={submit} className="flex max-h-[calc(100dvh-2rem)] flex-col">
        <DialogHeader title={t('merge.action')} closable={!pending} />
        <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
          <DialogDescription>
            {t(asNew ? 'merge.descriptionNew' : target ? 'merge.description' : 'merge.intro', {
              name: preview.data?.source_name ?? project.name,
            })}
          </DialogDescription>
          {loadingProjects ? <p role="status">{t('merge.loadingProjects')}</p> : null}
          {!loadingProjects && !error && targets.length === 0 ? (
            <p>{t('merge.noTargets')}</p>
          ) : null}
          {targets.length > 0 ? (
            <FormField label={t('merge.target')}>
              <Select
                value={targetId}
                disabled={pending}
                onChange={(event) => {
                  setTargetId(event.target.value)
                  setName('')
                  merge.reset()
                }}
              >
                <option value="" disabled>
                  {t('merge.choose')}
                </option>
                {groups
                  .filter((group) => group.choices.length > 0)
                  .map((group) => (
                    <optgroup key={group.workspace.id} label={group.workspace.name}>
                      {group.choices.map((item) => (
                        <option key={item.key} value={item.key}>
                          {item.label}
                        </option>
                      ))}
                    </optgroup>
                  ))}
              </Select>
            </FormField>
          ) : null}
          {target && preview.isFetching ? <p role="status">{t('merge.loadingPreview')}</p> : null}
          {error && apiError?.code !== 'project.merge_blocked' ? (
            <FormAlert>
              {translation
                ? t(`merge.errors.${translation}`, {
                    count: typeof count === 'number' ? count : undefined,
                    level: typeof level === 'number' ? number.format(level) : undefined,
                  })
                : errorMessage(error)}
            </FormAlert>
          ) : null}
          {blockers.length > 0 ? (
            <FormAlert>
              <p className="font-semibold">{t('merge.blockersTitle')}</p>
              <ul className="mt-1 list-disc space-y-1 ps-5">
                {blockers.map((blocker, index) => (
                  <li key={`${blocker.code}:${blocker.rank ?? index}`}>
                    {t(`merge.blockers.${blocker.code}`, {
                      count: blocker.count ?? undefined,
                      defaultValue: t('merge.blockers.unknown'),
                    })}
                    {blocker.names?.length ? (
                      <span className="block">
                        {new Intl.ListFormat(i18n.language).format(blocker.names)}
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </FormAlert>
          ) : null}
          {target && preview.data && !preview.isError ? (
            <>
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-fg">{t('merge.countsTitle')}</h3>
                <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                  {countKeys.map((key) => (
                    <li key={key}>
                      <span className="font-semibold text-fg tabular-nums">
                        {number.format(preview.data.counts[key])}
                      </span>{' '}
                      {t(`merge.counts.${key}`, { count: preview.data.counts[key] })}
                    </li>
                  ))}
                </ul>
                {preview.data.counts.sites > 0 ? (
                  <p className="text-sm">{t('merge.siteReview')}</p>
                ) : null}
              </div>
              {preview.data.level_mapping?.length ? (
                <div className="space-y-2 text-sm">
                  <h3 className="font-semibold text-fg">{t('merge.levels')}</h3>
                  <ul className="space-y-1">
                    {preview.data.level_mapping.map((level) => (
                      <li key={level.source_rank}>
                        {t('merge.level', {
                          source: level.source_name,
                          target: level.target_name ?? t('merge.missingLevel'),
                        })}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {preview.data.people_not_in_destination?.length ? (
                <div className="space-y-2 text-sm">
                  <h3 className="font-semibold text-fg">{t('merge.people')}</h3>
                  <p>
                    {t('merge.peopleDetails', {
                      count: preview.data.people_not_in_destination_count,
                      names: new Intl.ListFormat(i18n.language).format(
                        preview.data.people_not_in_destination.map((person) => person.name),
                      ),
                    })}
                  </p>
                </div>
              ) : null}
              {blockers.length === 0 ? (
                <>
                  <div aria-live="polite" className="space-y-2 text-sm">
                    <p className="font-semibold text-fg">
                      {t('merge.gain', { count: preview.data.gained_total })}
                    </p>
                    <GainedRows
                      workspaceId={target.workspace.id}
                      gained={preview.data.gained_access}
                    />
                  </div>
                  <FormField label={t('merge.confirmName', { name: preview.data.source_name })}>
                    <Input
                      value={name}
                      disabled={pending}
                      onChange={(event) => setName(event.target.value)}
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </FormField>
                </>
              ) : null}
            </>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button disabled={pending}>{t('project.cancel')}</Button>
          </DialogClose>
          <Button type="submit" variant="destructive" disabled={!canMerge} loading={pending}>
            {t('merge.submit')}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  )
}
