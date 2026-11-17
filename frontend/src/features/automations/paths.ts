/** URL builders of the automations feature, next to `paths.automations` in '@/lib/paths'. */
export const automationPaths = {
  home: (workspace: string) => `/w/${workspace}/automations`,
  rule: (workspace: string, ruleId: string) => `/w/${workspace}/automations/${ruleId}`,
  edit: (workspace: string, ruleId: string) => `/w/${workspace}/automations/${ruleId}/edit`,
  create: (workspace: string, projectId?: string | null) =>
    `/w/${workspace}/automations/new${projectId ? `?project=${projectId}` : ''}`,
}
