import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type SkillSummary = Schemas['SkillSummary']
export type Skill = Schemas['SkillOut']
export type SkillFile = Schemas['SkillFileOut']
export type SkillFileChange = Schemas['SkillFileChange']
export type SkillIssue = Schemas['SkillIssue']
export type SkillVersionSummary = Schemas['SkillVersionSummary']
export type SkillVersion = Schemas['SkillVersionOut']
export type SkillReview = Schemas['SkillReview']
export type SkillReviewFile = Schemas['SkillReviewFile']
export type SkillComment = Schemas['SkillCommentOut']
export type SkillDiff = Schemas['SkillDiff']
export type SkillUsage = Schemas['SkillUsageOut']
export type SkillPerson = Schemas['SkillPerson']
export type SkillDraftUpdate = Schemas['SkillDraftUpdate']
export type SkillDuplicated = Schemas['SkillDuplicated']

/** Query keys of the skills domain. Everything starts with 'skills'. */
export const skillKeys = {
  all: ['skills'] as const,
  list: (projectId: string, q = '') => ['skills', 'list', projectId, q] as const,
  lists: (projectId: string) => ['skills', 'list', projectId] as const,
  skill: (skillId: string) => ['skills', 'skill', skillId] as const,
  versions: (skillId: string) => ['skills', 'versions', skillId] as const,
  version: (versionId: string) => ['skills', 'version', versionId] as const,
  review: (versionId: string) => ['skills', 'review', versionId] as const,
  diff: (skillId: string, from: string | null, to: string | null) =>
    ['skills', 'diff', skillId, from, to] as const,
  usage: (skillId: string) => ['skills', 'usage', skillId] as const,
  /** The saves of a draft, as a mutation key. */
  save: (skillId: string) => ['skills', 'save', skillId] as const,
}

/** Refreshes every list, skill, version and review: after a decision, all of them move. */
function refreshAll(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: skillKeys.all })
}

/** The skills of a project the caller can read, by name; `q` searches their text. */
export function useSkills(projectId: string, q = '') {
  return useQuery({
    queryKey: skillKeys.list(projectId, q),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/skills', {
          params: { path: { project_id: projectId }, query: q ? { q } : {} },
        }),
      ),
    // A new search keeps the rows on show while it loads; another project never shows
    // the rows of the last one, whose actions would reach skills elsewhere.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === projectId ? previous : undefined,
    staleTime: 15_000,
  })
}

export function useSkill(skillId: string | undefined) {
  return useQuery({
    queryKey: skillKeys.skill(skillId ?? ''),
    queryFn: () =>
      unwrap(api.GET('/api/v1/skills/{skill_id}', { params: { path: { skill_id: skillId! } } })),
    enabled: Boolean(skillId),
    retry: (count, error) => count < 2 && !(error as { status?: number }).status,
  })
}

export function useCreateSkill(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (name: string) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/skills', {
          params: { path: { project_id: projectId } },
          body: { name },
        }),
      ),
    onSuccess: (skill) => {
      queryClient.setQueryData(skillKeys.skill(skill.id), skill)
      void queryClient.invalidateQueries({ queryKey: skillKeys.lists(projectId) })
    },
  })
}

/** A zip sent as the multipart body of an import. */
function zipBody(file: File, fields: Record<string, string> = {}): FormData {
  const form = new FormData()
  form.set('file', file, file.name)
  for (const [key, value] of Object.entries(fields)) form.set(key, value)
  return form
}

/** Imports a zip in the Agent Skills format as a new skill of the project: a draft. */
export function useImportSkill(projectId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (file: File) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/skills/import', {
          params: { path: { project_id: projectId } },
          body: { file: '' },
          bodySerializer: () => zipBody(file),
        }),
      ),
    onSuccess: (skill) => {
      queryClient.setQueryData(skillKeys.skill(skill.id), skill)
      void queryClient.invalidateQueries({ queryKey: skillKeys.lists(projectId) })
    },
  })
}

/** Replaces the draft of a skill with a zip, from the revision the caller saw. */
export function useImportDraft(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `skill-draft:${skillId}` },
    mutationFn: ({ file, expectedRevision }: { file: File; expectedRevision: number }) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/import', {
          params: { path: { skill_id: skillId } },
          body: { file: '', expected_revision: expectedRevision },
          bodySerializer: () => zipBody(file, { expected_revision: String(expectedRevision) }),
        }),
      ),
    onSuccess: (skill) => {
      queryClient.setQueryData(skillKeys.skill(skill.id), skill)
      void refreshAll(queryClient)
    },
  })
}

/** Saves the draft; the caller passes the revision it started from. */
export function useSaveDraft(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: skillKeys.save(skillId),
    scope: { id: `skill-draft:${skillId}` },
    mutationFn: (body: SkillDraftUpdate) =>
      unwrap(
        api.PATCH('/api/v1/skills/{skill_id}', {
          params: { path: { skill_id: skillId } },
          body,
        }),
      ),
    onSuccess: (skill) => {
      queryClient.setQueryData(skillKeys.skill(skill.id), skill)
      void queryClient.invalidateQueries({ queryKey: skillKeys.lists(skill.project_id) })
    },
  })
}

export function usePropose(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { expected_revision: number; note: string }) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/propose', {
          params: { path: { skill_id: skillId } },
          body,
        }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useSkillVersions(skillId: string | undefined) {
  return useQuery({
    queryKey: skillKeys.versions(skillId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/skills/{skill_id}/versions', {
          params: { path: { skill_id: skillId! } },
        }),
      ),
    enabled: Boolean(skillId),
  })
}

export function fetchSkillVersion(versionId: string): Promise<SkillVersion> {
  return unwrap(
    api.GET('/api/v1/skill-versions/{version_id}', {
      params: { path: { version_id: versionId } },
    }),
  )
}

/** Two versions compared, or a version with the draft (`to` null). */
export function useSkillDiff(
  skillId: string,
  from: string | null,
  to: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: skillKeys.diff(skillId, from, to),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/skills/{skill_id}/diff', {
          params: {
            path: { skill_id: skillId },
            query: {
              ...(from ? { from_version: from } : {}),
              ...(to ? { to_version: to } : {}),
            },
          },
        }),
      ),
    enabled,
  })
}

export const skillReviewQuery = (versionId: string) =>
  queryOptions({
    queryKey: skillKeys.review(versionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/skill-versions/{version_id}/review', {
          params: { path: { version_id: versionId } },
        }),
      ),
  })

export function useSkillReview(versionId: string | undefined) {
  return useQuery({ ...skillReviewQuery(versionId ?? ''), enabled: Boolean(versionId) })
}

export function useMarkSeen(versionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['SkillSeen']) =>
      unwrap(
        api.PUT('/api/v1/skill-versions/{version_id}/seen', {
          params: { path: { version_id: versionId } },
          body,
        }),
      ),
    onSuccess: (review) => queryClient.setQueryData(skillKeys.review(versionId), review),
  })
}

export function useAddComment(versionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['SkillCommentIn']) =>
      unwrap(
        api.POST('/api/v1/skill-versions/{version_id}/comments', {
          params: { path: { version_id: versionId } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: skillKeys.review(versionId) }),
  })
}

export function useDeleteComment(versionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (commentId: string) =>
      unwrap(
        api.DELETE('/api/v1/skill-comments/{comment_id}', {
          params: { path: { comment_id: commentId } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: skillKeys.review(versionId) }),
  })
}

export type Decision = 'approve' | 'request-changes'

export function useDecide(versionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      decision,
      contentHash,
      note,
    }: {
      decision: Decision
      contentHash: string
      note: string
    }) => {
      const options = {
        params: { path: { version_id: versionId } },
        body: { content_hash: contentHash, note },
      }
      return unwrap(
        decision === 'approve'
          ? api.POST('/api/v1/skill-versions/{version_id}/approve', options)
          : api.POST('/api/v1/skill-versions/{version_id}/request-changes', options),
      )
    },
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useWithdraw(versionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/skill-versions/{version_id}/withdraw', {
          params: { path: { version_id: versionId } },
        }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useRollback(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { version_id: string; note: string }) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/rollback', {
          params: { path: { skill_id: skillId } },
          body,
        }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useSuspend(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/suspend', {
          params: { path: { skill_id: skillId } },
        }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useTrashSkill() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (skillId: string) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/trash', { params: { path: { skill_id: skillId } } }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useRestoreSkill() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (skillId: string) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/restore', {
          params: { path: { skill_id: skillId } },
        }),
      ),
    onSuccess: () => refreshAll(queryClient),
  })
}

export function useDuplicateSkill(skillId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { project_id: string; dry_run?: boolean; confirm_widening?: boolean }) =>
      unwrap(
        api.POST('/api/v1/skills/{skill_id}/duplicate', {
          params: { path: { skill_id: skillId } },
          body,
        }),
      ),
    onSuccess: (result) => {
      if (result.skill) void refreshAll(queryClient)
    },
  })
}

export function useSkillUsage(skillId: string | undefined) {
  return useQuery({
    queryKey: skillKeys.usage(skillId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/skills/{skill_id}/usage', { params: { path: { skill_id: skillId! } } }),
      ),
    enabled: Boolean(skillId),
  })
}

/** Records that the caller downloaded the zip of a version for Claude.ai. */
export function reportZipDownload(skillId: string, contentHash: string): Promise<void> {
  return unwrap(
    api.POST('/api/v1/skills/{skill_id}/usage', {
      params: { path: { skill_id: skillId } },
      body: { client: 'claude_ai', content_hash: contentHash },
    }),
  ).then(() => undefined)
}
