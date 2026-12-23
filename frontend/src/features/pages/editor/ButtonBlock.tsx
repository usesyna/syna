/*
 * A button in the page. Its address says what it does: a page of the web, a new row in a
 * database (`syna://database/<id>/new`, `/new/<template id>` from a template) or a run of an automation (`syna://automation/<id>`).
 */
import { createReactBlockSpec } from '@blocknote/react'
import { useMutation } from '@tanstack/react-query'
import { Check, ExternalLink, Pencil, Play, Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button, IconButton } from '@/components/ui/Button'
import { Input, Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { useRules } from '@/features/automations/api'
import { useDatabase, useWorkspaceDatabases } from '@/features/databases/api'
import { useToast } from '@/lib/toast'
import { pagePaths } from '../paths'
import { webAddress } from './embedAddress'
import { takeFresh } from './freshBlocks'
import { useReferences } from './references'

export type ButtonKind = 'link' | 'row' | 'automation'

const ID = '[0-9a-fA-F-]{36}'

/** What the address of a button stands for; null when it does nothing. */
export function buttonTarget(
  url: string,
): { kind: ButtonKind; target: string; template?: string } | null {
  const row = new RegExp(`^syna://database/(${ID})/new(?:/(${ID}))?$`).exec(url)
  if (row?.[1]) return { kind: 'row', target: row[1], template: row[2] }
  const rule = new RegExp(`^syna://automation/(${ID})$`).exec(url)?.[1]
  if (rule) return { kind: 'automation', target: rule }
  return webAddress(url) ? { kind: 'link', target: url } : null
}

export function buttonAddress(kind: ButtonKind, target: string, template = ''): string | null {
  if (kind === 'link') return webAddress(target)
  if (!target) return null
  if (kind === 'automation') return `syna://automation/${target}`
  return `syna://database/${target}/new${template ? `/${template}` : ''}`
}

export const buttonBlockSpec = createReactBlockSpec(
  {
    type: 'button',
    propSchema: { label: { default: '' }, url: { default: '' } },
    content: 'none',
  },
  {
    render: function ButtonRender({ block, editor }) {
      return (
        <PageButton
          blockId={block.id}
          {...block.props}
          editable={editor.isEditable}
          onChange={(props) => editor.updateBlock(block, { type: 'button', props })}
        />
      )
    },
    toExternalHTML: ({ block }) =>
      webAddress(block.props.url) ? (
        <p>
          <a href={block.props.url}>{block.props.label || block.props.url}</a>
        </p>
      ) : (
        <p>{block.props.label}</p>
      ),
  },
)

const ICONS = { link: ExternalLink, row: Plus, automation: Play }

function PageButton({
  blockId,
  label,
  url,
  editable,
  onChange,
}: {
  blockId: string
  label: string
  url: string
  editable: boolean
  onChange: (props: { label: string; url: string }) => void
}) {
  const { t } = useTranslation('pages')
  const workspace = useReferences()?.workspace
  const navigate = useNavigate()
  const notify = useToast()
  const [open, setOpen] = useState(false)
  const found = buttonTarget(url)
  useEffect(() => {
    // After the "/" menu gave the focus back to the editor.
    const timer = setTimeout(() => {
      if (takeFresh(blockId)) setOpen(true)
    }, 0)
    return () => clearTimeout(timer)
  }, [blockId])

  const press = useMutation({
    mutationFn: async () => {
      if (found?.kind === 'row') {
        const row = await unwrap(
          api.POST('/api/v1/databases/{database_id}/rows', {
            params: { path: { database_id: found.target } },
            body: { title: '', ...(found.template ? { template_id: found.template } : {}) },
          }),
        )
        if (workspace) void navigate(pagePaths.page(workspace.slug, '-', row.id))
      } else if (found?.kind === 'automation') {
        await unwrap(
          api.POST('/api/v1/automation-rules/{rule_id}/run', {
            params: { path: { rule_id: found.target } },
          }),
        )
        notify({ title: t('button.started') })
      }
    },
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
  })

  const Icon = found ? ICONS[found.kind] : Plus
  const text = label || t('button.title')
  return (
    <div contentEditable={false} className="group/button flex items-center gap-1 py-1">
      {found?.kind === 'link' ? (
        <Button asChild variant="secondary" size="sm" className="syna-card max-w-full">
          <a href={found.target} target="_blank" rel="noopener noreferrer">
            <span className="truncate">{text}</span>
            <Icon aria-hidden className="size-3.5 shrink-0" />
          </a>
        </Button>
      ) : (
        <Button
          variant="secondary"
          size="sm"
          disabled={!found}
          loading={press.isPending}
          onClick={() => press.mutate()}
          className="max-w-full"
        >
          {press.isSuccess && found?.kind === 'automation' ? (
            <Check aria-hidden className="size-3.5 shrink-0" />
          ) : (
            <Icon aria-hidden className="size-3.5 shrink-0" />
          )}
          <span className="truncate">{text}</span>
        </Button>
      )}
      {editable ? (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <IconButton
              label={t('button.edit', { label: text })}
              icon={<Pencil aria-hidden className="size-3.5" />}
              tooltip={false}
              className="opacity-0 group-hover/button:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
            />
          </PopoverTrigger>
          <PopoverContent align="start" className="w-80 p-3">
            <ButtonFields
              label={label}
              url={url}
              onSave={(props) => {
                setOpen(false)
                onChange(props)
              }}
            />
          </PopoverContent>
        </Popover>
      ) : null}
    </div>
  )
}

function ButtonFields({
  label,
  url,
  onSave,
}: {
  label: string
  url: string
  onSave: (props: { label: string; url: string }) => void
}) {
  const { t } = useTranslation('pages')
  const workspaceId = useReferences()?.workspace.id ?? ''
  const now = buttonTarget(url)
  const [name, setName] = useState(label)
  const [kind, setKind] = useState<ButtonKind>(now?.kind ?? 'link')
  const [target, setTarget] = useState(now?.target ?? '')
  const [template, setTemplate] = useState(now?.template ?? '')
  const templates = useDatabase(kind === 'row' && target ? target : undefined).data?.templates
  const databases = useWorkspaceDatabases(workspaceId, kind === 'row' && Boolean(workspaceId))
  const rules = useRules(workspaceId)
  const address = buttonAddress(kind, target, template)
  // Rules that act on the event of a row have nothing to do on their own.
  const runnable = (rules.data ?? []).filter(
    (rule) => rule.enabled && rule.action.type !== 'webhook' && !('steps' in rule.action),
  )
  const choices =
    kind === 'row'
      ? (databases.data ?? []).map(({ id, title }) => ({ id, name: title || t('untitled') }))
      : runnable.map((rule) => ({ id: rule.id, name: rule.name }))

  return (
    <form
      className="grid gap-3"
      onKeyDown={(event) => event.stopPropagation()}
      onSubmit={(event) => {
        event.preventDefault()
        event.stopPropagation()
        if (address) onSave({ label: name.trim(), url: address })
      }}
    >
      <label className="grid gap-1 text-xs font-medium text-fg-muted">
        {t('button.label')}
        <Input
          autoFocus
          value={name}
          maxLength={200}
          placeholder={t('button.title')}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <label className="grid gap-1 text-xs font-medium text-fg-muted">
        {t('button.action')}
        <Select
          aria-label={t('button.action')}
          value={kind}
          onChange={(event) => {
            setKind(event.target.value as ButtonKind)
            setTarget('')
            setTemplate('')
          }}
        >
          <option value="link">{t('button.link')}</option>
          <option value="row">{t('button.row')}</option>
          <option value="automation">{t('button.automation')}</option>
        </Select>
      </label>
      {kind === 'link' ? (
        <label className="grid gap-1 text-xs font-medium text-fg-muted">
          {t('web.link')}
          <Input
            value={target}
            inputMode="url"
            placeholder="https://"
            onChange={(event) => setTarget(event.target.value)}
          />
        </label>
      ) : (
        <label className="grid gap-1 text-xs font-medium text-fg-muted">
          {kind === 'row' ? t('button.database') : t('button.rule')}
          <Select
            aria-label={kind === 'row' ? t('button.database') : t('button.rule')}
            value={target}
            onChange={(event) => {
              setTarget(event.target.value)
              setTemplate('')
            }}
          >
            <option value="">{t('button.choose')}</option>
            {choices.map((choice) => (
              <option key={choice.id} value={choice.id}>
                {choice.name}
              </option>
            ))}
          </Select>
        </label>
      )}
      {kind === 'row' && templates?.length ? (
        <label className="grid gap-1 text-xs font-medium text-fg-muted">
          {t('button.template')}
          <Select
            aria-label={t('button.template')}
            value={template}
            onChange={(event) => setTemplate(event.target.value)}
          >
            <option value="">{t('button.emptyRow')}</option>
            {templates.map((choice) => (
              <option key={choice.id} value={choice.id}>
                {choice.name}
              </option>
            ))}
          </Select>
        </label>
      ) : null}
      {kind === 'automation' ? (
        <p className="text-xs text-fg-subtle">{t('button.automationNote')}</p>
      ) : null}
      <Button type="submit" size="sm" disabled={!address} className="justify-self-end">
        {t('button.save')}
      </Button>
    </form>
  )
}
