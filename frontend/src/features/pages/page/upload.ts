/** Where an uploaded attachment is read from, with the session of whoever opens the page. */
export function attachmentUrl(id: string): string {
  return `/api/v1/attachments/${id}/content`
}

/**
 * Uploads a file into the project at the level of the page, so that an image
 * is never less confidential than the page that shows it. Reports progress
 * from 0 to 1; resolves to the URL to embed.
 */
export function uploadAttachment(
  file: File,
  projectId: string,
  levelRank: number,
  onProgress: (fraction: number) => void,
): Promise<string> {
  return new Promise((resolve, reject) => {
    const body = new FormData()
    body.append('file', file)
    body.append('level_rank', String(levelRank))
    const request = new XMLHttpRequest()
    request.open('POST', `/api/v1/projects/${projectId}/attachments`)
    request.withCredentials = true
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    request.onload = () => {
      if (request.status === 201) {
        const { id } = JSON.parse(request.responseText) as { id: string }
        resolve(attachmentUrl(id))
      } else {
        reject(new Error(`Upload failed with status ${request.status}`))
      }
    }
    request.onerror = () => reject(new Error('Upload failed'))
    request.send(body)
  })
}
