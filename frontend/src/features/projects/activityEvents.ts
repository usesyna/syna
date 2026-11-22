const eventName = 'project-activity-edited'

export function projectActivityEdited(projectId: string | null | undefined) {
  if (projectId) window.dispatchEvent(new CustomEvent(eventName, { detail: projectId }))
}

export function onProjectActivityEdited(projectId: string, refresh: () => void) {
  const listener = (event: Event) => {
    if ((event as CustomEvent<string>).detail === projectId) refresh()
  }
  window.addEventListener(eventName, listener)
  return () => window.removeEventListener(eventName, listener)
}
