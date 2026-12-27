import { CircleAlert, Play } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { attachmentUrl } from '../api'
import type { Attachment } from '../api'
import { VoicePlayer } from './VoicePlayer'

// Longer transcripts are folded: a voice message is read at a glance.
const FOLD_AT = 280

export function mediaKind(attachment: Attachment): 'audio' | 'video' | null {
  if (attachment.content_type.startsWith('audio/')) return 'audio'
  if (attachment.content_type.startsWith('video/')) return 'video'
  return null
}

/** A recording or a video played in the message, with what is said in it under it. */
export function MediaCard({ conversationId, file }: { conversationId: string; file: Attachment }) {
  const { t } = useTranslation('conversations')
  const [source, setSource] = useState<string | null>(null)
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle')
  const [whole, setWhole] = useState(false)
  useEffect(() => () => void (source && URL.revokeObjectURL(source)), [source])

  // The server sends files to be saved, never to be run by the page: the bytes are
  // fetched when the person wants to play them, and played from memory.
  async function load() {
    setState('loading')
    try {
      const response = await fetch(attachmentUrl(conversationId, file.id))
      if (!response.ok) throw new Error(String(response.status))
      const bytes = await response.arrayBuffer()
      setSource(URL.createObjectURL(new Blob([bytes], { type: file.content_type })))
      setState('idle')
    } catch {
      setState('failed')
    }
  }

  const text = file.transcript ?? ''
  const folded = text.length > FOLD_AT && !whole
  return (
    <div className="grid w-96 max-w-full gap-2 rounded-xl border border-border bg-surface p-3">
      {mediaKind(file) === 'audio' ? (
        <VoicePlayer
          url={attachmentUrl(conversationId, file.id)}
          type={file.content_type}
          size={file.size_bytes}
        />
      ) : source ? (
        <video
          controls
          autoPlay
          src={source}
          aria-label={file.file_name}
          className="max-h-80 w-full rounded-sm"
        />
      ) : (
        <div className="flex items-center gap-2">
          <Button size="sm" loading={state === 'loading'} onClick={() => void load()}>
            <Play aria-hidden />
            {t('voice.watch')}
          </Button>
          <span className="min-w-0 truncate text-xs text-fg-subtle">{file.file_name}</span>
        </div>
      )}
      {state === 'failed' ? (
        <p role="alert" className="flex items-center gap-1.5 text-xs text-danger-text">
          <CircleAlert aria-hidden className="size-3.5" />
          {t('voice.playFailed')}
        </p>
      ) : null}
      {file.transcript_state === 'pending' ? (
        <p className="text-xs text-fg-subtle">{t('voice.pending')}</p>
      ) : file.transcript_state === 'failed' ? (
        <p className="text-xs text-fg-subtle">{t('voice.failed')}</p>
      ) : file.transcript_state === 'done' ? (
        <div className="text-sm whitespace-pre-wrap text-fg-muted">
          {text ? (folded ? `${text.slice(0, FOLD_AT).trimEnd()}…` : text) : t('voice.silent')}
          {text.length > FOLD_AT ? (
            <Button size="xs" variant="ghost" className="ml-1" onClick={() => setWhole(!whole)}>
              {t(whole ? 'voice.less' : 'voice.more')}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
