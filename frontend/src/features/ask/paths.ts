/** URL builders of Ask Syna, next to the shared ones in '@/lib/paths'. */
export const askPaths = {
  conversation: (workspace: string, conversationId: string) =>
    `/w/${workspace}/ask/${conversationId}`,
  unanswered: (workspace: string) => `/w/${workspace}/health/unanswered`,
  /** The ask screen, asking this question as soon as it opens. */
  question: (workspace: string, question: string) =>
    `/w/${workspace}/ask?q=${encodeURIComponent(question)}`,
}
