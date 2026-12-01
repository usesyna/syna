import { askPaths } from '@/features/ask/paths'

/** URL builders of the knowledge health screens. */
export const healthPaths = {
  pages: (workspace: string) => `/w/${workspace}/health`,
  unanswered: askPaths.unanswered,
  contradictions: (workspace: string) => `/w/${workspace}/health/contradictions`,
}
