import { useInstance } from '@/api/hooks'
import { MAX_FILE_MB } from './limits'

/** How many bytes one uploaded file may have on this instance. */
export function useUploadLimit(): number {
  return (useInstance().data?.upload_max_mb ?? MAX_FILE_MB) * 1024 * 1024
}
