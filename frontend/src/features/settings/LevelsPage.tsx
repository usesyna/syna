import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useLevels } from '@/api/hooks'
import type { Level } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag, levelName } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useMembers } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { placements, readersOf } from './levels'
import type { Placement } from './levels'
import { SettingsPage } from './SettingsPage'

export function LevelsPage() {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id)
  const members = useMembers(workspace.id)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<Level | null>(null)
  const active = members.data?.filter((member) => member.status === 'active').length

  return (
    <SettingsPage
      title={t('levels.title')}
      lead={t('levels.lead')}
      actions={
        <Button variant="primary" onClick={() => setAdding(true)} disabled={!levels.data}>
          <Plus aria-hidden />
          {t('levels.add')}
        </Button>
      }
    >
      <Callout className="mb-6">{t('levels.order')}</Callout>
      {levels.isPending ? (
        <ListLoading rows={4} />
      ) : levels.isError ? (
        <LoadError error={levels.error} onRetry={levels.refetch} className="p-0 sm:p-0" />
      ) : (
        <ol aria-label={t('levels.listLabel')} className="border-y border-border">
          {levels.data.map((level, index) => (
            <li
              key={level.id}
              className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border py-3 last:border-b-0"
            >
              <span className="w-5 text-sm text-fg-subtle tabular-nums">{index + 1}</span>
              <LevelTag level={level} />
              <span className="min-w-0 flex-1 text-sm text-fg-muted">
                {members.data && active !== undefined
                  ? t('levels.readers', {
                      count: readersOf(level.rank, members.data),
                      total: active,
                    })
                  : null}
              </span>
              <Button
                size="sm"
                variant="ghost"
                aria-label={t('levels.editLabel', { name: levelName(level, tCommon) })}
                onClick={() => setEditing(level)}
              >
                <Pencil aria-hidden />
                {t('levels.edit')}
              </Button>
            </li>
          ))}
        </ol>
      )}

      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="w-120">
          {adding && levels.data ? (
            <AddLevelForm levels={levels.data} onDone={() => setAdding(false)} />
          ) : null}
        </DialogContent>
      </Dialog>
      <Dialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="w-120">
          {editing ? <EditLevelForm level={editing} onDone={() => setEditing(null)} /> : null}
        </DialogContent>
      </Dialog>
    </SettingsPage>
  )
}

function placementLabel(
  placement: Placement,
  t: ReturnType<typeof useTranslation<'settings'>>['t'],
  name: (level: Level) => string,
): string {
  if (placement.kind === 'top') return t('levels.placeTop', { level: name(placement.below) })
  if (placement.kind === 'bottom') return t('levels.placeBottom', { level: name(placement.above) })
  return t('levels.placeBetween', { below: name(placement.below), above: name(placement.above) })
}

function AddLevelForm({ levels, onDone }: { levels: Level[]; onDone: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const options = placements(levels)
  const [name, setName] = useState('')
  const [rank, setRank] = useState(options[0]?.rank ?? 0)
  const placement = options.find((option) => option.rank === rank) ?? options[0]
  // A new level starts with the color of its neighbour, then can be changed.
  const neighbour = placement ? ('below' in placement ? placement.below : placement.above) : null
  const [color, setColor] = useState<string | null>(null)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/levels', {
          params: { path: { workspace_id: workspace.id } },
          body: { name: trimmed, rank, color: color ?? neighbour?.color ?? levels[0]!.color },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.levels(workspace.id) })
      notify({ title: t('levels.added', { name: trimmed }) })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!trimmed || !placement) return
    create.mutate()
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('levels.addTitle')} />
      <DialogBody className="space-y-5">
        <DialogDescription>{t('levels.addLead')}</DialogDescription>
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField
          label={t('levels.name')}
          error={showErrors && !trimmed ? t('levels.nameRequired') : undefined}
        >
          <Input
            autoFocus
            maxLength={60}
            autoComplete="off"
            placeholder={t('levels.namePlaceholder')}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <FormField label={t('levels.position')} help={t('levels.positionHelp')}>
          <Select value={rank} onChange={(event) => setRank(Number(event.target.value))}>
            {options.map((option) => (
              <option key={option.rank} value={option.rank}>
                {placementLabel(option, t, (level) => levelName(level, tCommon))}
              </option>
            ))}
          </Select>
        </FormField>
        <ColorField value={color ?? neighbour?.color ?? levels[0]!.color} onChange={setColor} />
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('levels.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={create.isPending}>
          {t('levels.addSubmit')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function EditLevelForm({ level, onDone }: { level: Level; onDone: () => void }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [name, setName] = useState(level.name)
  const [color, setColor] = useState(level.color)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  const update = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/levels/{level_id}', {
          params: { path: { workspace_id: workspace.id, level_id: level.id } },
          body: {
            name: trimmed !== level.name ? trimmed : undefined,
            color: color !== level.color ? color : undefined,
          },
        }),
      ),
    onSuccess: async (updated) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.levels(workspace.id) })
      notify({ title: t('levels.saved', { name: updated.name }) })
      onDone()
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!trimmed) return
    if (trimmed === level.name && color === level.color) return onDone()
    update.mutate()
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogHeader title={t('levels.editTitle', { name: level.name })} />
      <DialogBody className="space-y-5">
        <DialogDescription>{t('levels.editLead')}</DialogDescription>
        {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
        <FormField
          label={t('levels.name')}
          help={t('levels.nameHelp')}
          error={showErrors && !trimmed ? t('levels.nameRequired') : undefined}
        >
          <Input
            autoFocus
            maxLength={60}
            autoComplete="off"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <ColorField value={color} onChange={setColor} />
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button>{t('levels.cancel')}</Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={update.isPending}>
          {t('levels.save')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function ColorField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const { t } = useTranslation('settings')
  return (
    <FormField label={t('levels.color')} help={t('levels.colorHelp')}>
      <Input
        type="color"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-16 cursor-pointer p-1"
      />
    </FormField>
  )
}
