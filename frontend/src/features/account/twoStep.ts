import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'

export const twoStepKeys = { status: ['two-step'] as const, sessions: ['sessions'] as const }

/** Whether two-step verification is on for the signed-in person, and what is left of recovery. */
export function useTwoStepStatus() {
  return useQuery({
    queryKey: twoStepKeys.status,
    queryFn: () => unwrap(api.GET('/api/v1/auth/two-step')),
  })
}

/** The secret in groups of four, easier to read aloud or type into an app by hand. */
export function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, '').replace(/(.{4})(?=.)/g, '$1 ')
}

interface RecoveryFile {
  title: string
  account: string
  created: string
  note: string
  codes: string[]
}

/** The plain text a person keeps: recovery codes with what they are for. */
export function recoveryFileText({ title, account, created, note, codes }: RecoveryFile): string {
  const width = String(codes.length).length
  return [
    title,
    '',
    account,
    created,
    '',
    note,
    '',
    ...codes.map((code, index) => `${String(index + 1).padStart(width, ' ')}. ${code}`),
    '',
  ].join('\n')
}

/** Saves text as a file through the browser. */
export function downloadText(filename: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
