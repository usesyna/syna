import { Plus } from 'lucide-react'
import { Suspense, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useDeleteSnippet, useSaveSnippet, useSnippets } from '@/features/snippets/api'
import type { Snippet } from '@/features/snippets/api'
import { snippetPreview } from '@/features/snippets/insert'
import { useToast } from '@/lib/toast'
import { Choices, Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Ask, Item, Items, LineFailed, touch } from '../pieces'

const SnippetEditor = lazyWithRecovery(() => import('@/features/snippets/SnippetEditor'))

const SCOPES = ['personal', 'workspace'] as const

/** The texts to insert with "/": the person's own, and those of the workspace its admins keep. */
export function SnippetsLine() {
  const { t } = useTranslation('snippets')
  const workspace = useCurrentWorkspace()
  const snippets = useSnippets()
  const [editing, setEditing] = useState<Snippet | 'new' | null>(null)
  if (snippets.isError) return <LineFailed id="ws.snippets" query={snippets} />
  const groups = SCOPES.map((scope) => ({
    scope,
    label: t(scope === 'personal' ? 'mine' : 'workspace'),
    list: (snippets.data ?? []).filter((snippet) => snippet.scope === scope),
  })).filter(({ list }) => list.length)
  const value = !snippets.data
    ? undefined
    : groups
        .map(({ scope, list }) =>
          t(scope === 'personal' ? 'summary.mine' : 'summary.workspace', { count: list.length }),
        )
        .join(', ') || t('none')
  return (
    <>
      <Line id="ws.snippets" value={value}>
        <div className="grid gap-3">
          <Help>{t('help')}</Help>
          {groups.map(({ scope, label, list }) => (
            <div key={scope}>
              {workspace.kind === 'personal' ? null : (
                <p className="text-sm font-semibold text-fg-muted">{label}</p>
              )}
              <Items label={label}>
                {list.map((snippet) => (
                  <Item
                    key={snippet.id}
                    title={snippet.name}
                    sub={<span className="line-clamp-1">{snippetPreview(snippet.body)}</span>}
                    end={
                      snippet.can_edit ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className={touch}
                          aria-label={t('editNamed', { name: snippet.name })}
                          onClick={() => setEditing(snippet)}
                        >
                          {t('edit')}
                        </Button>
                      ) : null
                    }
                  />
                ))}
              </Items>
            </div>
          ))}
          <Button className={`justify-self-start ${touch}`} onClick={() => setEditing('new')}>
            <Plus aria-hidden />
            {t('add')}
          </Button>
        </div>
      </Line>
      {editing ? (
        <SnippetDialog
          snippet={editing === 'new' ? null : editing}
          shares={workspace.kind !== 'personal' && isAdminRole(workspace.role)}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </>
  )
}

function SnippetDialog({
  snippet,
  shares,
  onClose,
}: {
  snippet: Snippet | null
  shares: boolean
  onClose: () => void
}) {
  const { t } = useTranslation('snippets')
  const notify = useToast()
  const save = useSaveSnippet(snippet?.id ?? null)
  const remove = useDeleteSnippet()
  const [name, setName] = useState(snippet?.name ?? '')
  const [body, setBody] = useState(snippet?.body ?? '')
  const [scope, setScope] = useState<Snippet['scope']>(snippet?.scope ?? 'personal')
  const [touched, setTouched] = useState(false)
  const [deleting, setDeleting] = useState(false)

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!name.trim() || !body.trim() || save.isPending) return
    save.mutate(
      { name: name.trim(), body, scope },
      {
        onSuccess: () => {
          onClose()
          notify({ title: t('saved') })
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-150" aria-describedby={undefined}>
        <DialogHeader title={snippet ? snippet.name : t('add')} />
        <form onSubmit={submit} noValidate>
          <DialogBody className="grid gap-4 space-y-0 text-fg">
            {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
            <FormField
              label={t('name')}
              error={touched && !name.trim() ? t('nameRequired') : undefined}
            >
              <Input
                autoFocus={!snippet}
                value={name}
                maxLength={80}
                autoComplete="off"
                placeholder={t('namePlaceholder')}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <FormField
              label={t('text')}
              error={touched && !body.trim() ? t('textRequired') : undefined}
            >
              <Suspense fallback={<div className="h-54" />}>
                <SnippetEditor body={snippet?.body ?? ''} onChange={setBody} />
              </Suspense>
            </FormField>
            {shares && !snippet ? (
              <div className="grid gap-1.5">
                <p className="text-sm font-semibold">{t('who')}</p>
                <Choices<Snippet['scope']>
                  label={t('who')}
                  value={scope}
                  onChoose={setScope}
                  options={SCOPES.map((value) => ({
                    value,
                    label: t(value === 'personal' ? 'onlyMe' : 'everyone'),
                  }))}
                />
              </div>
            ) : null}
          </DialogBody>
          <DialogFooter>
            {snippet ? (
              <Button
                variant="ghost"
                className={`mr-auto text-danger-text ${touch}`}
                onClick={() => setDeleting(true)}
              >
                {t('delete')}
              </Button>
            ) : null}
            <DialogClose asChild>
              <Button variant="ghost" className={touch}>
                {t('cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" className={touch} loading={save.isPending}>
              {t('save')}
            </Button>
          </DialogFooter>
        </form>
        {snippet ? (
          <Ask
            open={deleting}
            onOpenChange={setDeleting}
            title={t('deleteTitle', { name: snippet.name })}
            confirmLabel={t('deleteConfirm')}
            destructive
            pending={remove.isPending}
            error={remove.error}
            onConfirm={() =>
              remove.mutate(snippet.id, {
                onSuccess: () => {
                  onClose()
                  notify({ title: t('deleted') })
                },
              })
            }
          >
            <p>{t('deleteBody')}</p>
          </Ask>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
