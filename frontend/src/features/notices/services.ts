export type Service = 'model' | 'email'
export type NoticeContext = 'ask' | 'living' | 'invite' | 'notifications'

/** What the instance reports about its optional services, by the name the API gives them. */
export const SERVICE_FLAGS: Record<Service, string> = {
  model: 'chat_model',
  email: 'email',
}

/** True when the instance says a service is not set up; undefined while that is not known. */
export function isMissing(
  service: Service,
  services: Record<string, boolean> | null | undefined,
): boolean | undefined {
  if (!services) return undefined
  const flag = services[SERVICE_FLAGS[service]]
  return flag === undefined ? undefined : !flag
}

const key = (userId: string, service: Service, context: NoticeContext) =>
  `syna.notice.${service}.${context}.${userId}`

/** The place is the browser: the server keeps no record of a notice that was waved away. */
export function isHidden(userId: string, service: Service, context: NoticeContext): boolean {
  try {
    return localStorage.getItem(key(userId, service, context)) === 'hidden'
  } catch {
    return false
  }
}

export function hide(userId: string, service: Service, context: NoticeContext): void {
  try {
    localStorage.setItem(key(userId, service, context), 'hidden')
  } catch {
    // Storage unavailable: it stays hidden until the page reloads.
  }
}
