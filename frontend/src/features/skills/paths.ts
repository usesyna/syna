/** URL builders of the skills feature, next to the project ones in '@/lib/paths'. */
export const skillPaths = {
  list: (workspace: string, project: string) => `/w/${workspace}/p/${project}/skills`,
  agents: (workspace: string, project: string) => `/w/${workspace}/p/${project}/skills/agents`,
  skill: (workspace: string, project: string, skillId: string) =>
    `/w/${workspace}/p/${project}/skills/${skillId}`,
  review: (workspace: string, project: string, skillId: string) =>
    `/w/${workspace}/p/${project}/skills/${skillId}/review`,
  versions: (workspace: string, project: string, skillId: string) =>
    `/w/${workspace}/p/${project}/skills/${skillId}/versions`,
  usage: (workspace: string, project: string, skillId: string) =>
    `/w/${workspace}/p/${project}/skills/${skillId}/usage`,
}
