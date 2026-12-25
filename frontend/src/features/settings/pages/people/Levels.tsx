import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useLevels } from '@/api/hooks'
import type { Level } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag, levelName } from '@/components/LevelTag'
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
import { Input, Select } from '@/components/ui/Input'
import { useMembers } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { placements, readersOf } from '../../levels'
import type { Placement } from '../../levels'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Item, Items, LineFailed, touch } from '../pieces'
import { isIn } from './data'

/** The confidentiality levels: everyone reads their names, who manages it edits them. */
export function LevelsLine() {
  const { t, i18n } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id)
  if (levels.isError) return <LineFailed id="ws.levels" query={levels} />
  const mine =
    workspace.role === 'owner'
      ? undefined
      : levels.data?.filter((level) => level.rank <= workspace.clearance_rank).at(-1)
  return (
    <Line
      id="ws.levels"
      value={
        levels.data &&
        joinNames(
          levels.data.map((level) => levelName(level, tCommon)),
          i18n.language,
        )
      }
      why={mine ? t('wsPeople.levels.upTo', { level: levelName(mine, tCommon) }) : undefined}
    >
      <Levels levels={levels.data ?? []} />
    </Line>
  )
}

function Levels({ levels }: { levels: Level[] }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  // A guest reads no project, so no level of what is inside.
  const members = useMembers(workspace.id).data?.filter(
    (member) => member.role !== 'guest' && isIn(member),
  )
  const [editing, setEditing] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)

  const readers = (rank: number) => {
    if (!members) return undefined
    const count = readersOf(rank, members)
    if (count === members.length) return t('wsPeople.levels.everyone')
    return count ? t('wsPeople.levels.readers', { count }) : t('wsPeople.levels.nobody')
  }
  return (
    <div className="grid gap-3">
      <Items>
        {levels.map((level) =>
          editing === level.id ? (
            <li key={level.id} className="py-2">
              <EditLevel level={level} onDone={() => setEditing(null)} />
            </li>
          ) : (
            <Item
              key={level.id}
              title={
                <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="min-w-27">
                    <LevelTag level={level} />
                  </span>
                  <span className="text-fg-muted">{readers(level.rank)}</span>
                </span>
              }
              end={
                <Button
                  size="sm"
                  variant="ghost"
                  className={touch}
                  aria-label={t('wsPeople.levels.editLabel', { level: levelName(level, tCommon) })}
                  onClick={() => setEditing(level.id)}
                >
                  {t('wsPeople.levels.edit')}
                </Button>
              }
            />
          ),
        )}
      </Items>
      <div>
        <Button
          size="sm"
          className={touch}
          disabled={!levels.length}
          onClick={() => setAdding(true)}
        >
          <Plus aria-hidden />
          {t('wsPeople.levels.add')}
        </Button>
      </div>
      <Help>{t('wsPeople.levels.help')}</Help>
      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="w-120">
          {adding ? <AddLevel levels={levels} onDone={() => setAdding(false)} /> : null}
        </DialogContent>
      </Dialog>
    </div>
  )
}

const hue = 'w-14 shrink-0 cursor-pointer p-1 max-[760px]:h-11'

function EditLevel({ level, onDone }: { level: Level; onDone: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const { save, saving } = useSaveLine('ws.levels')
  // A level never renamed is called in the language of whoever reads: it stays so until its
  // name is really changed.
  const shown = levelName(level, tCommon)
  const [name, setName] = useState(shown)
  const [color, setColor] = useState(level.color)
  const [told, setTold] = useState(false)
  const trimmed = name.trim()

  const change = async (body: { name?: string; color?: string }) => {
    await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}/levels/{level_id}', {
        params: { path: { workspace_id: workspace.id, level_id: level.id } },
        body,
      }),
    )
    await queryClient.invalidateQueries({ queryKey: queryKeys.levels(workspace.id) })
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setTold(true)
    if (!trimmed) return
    const renamed = trimmed !== shown
    const recoloured = color !== level.color
    if (!renamed && !recoloured) return onDone()
    const done = await save(
      () => change({ name: renamed ? trimmed : undefined, color: recoloured ? color : undefined }),
      {
        undo: () =>
          change({
            name: renamed ? level.name : undefined,
            color: recoloured ? level.color : undefined,
          }),
        keepOpen: true,
      },
    )
    if (done) onDone()
  }

  return (
    <form noValidate onSubmit={(event) => void submit(event)}>
      <FormField
        label={<span className="sr-only">{t('wsPeople.levels.name')}</span>}
        error={told && !trimmed ? t('wsPeople.levels.required') : undefined}
      >
        <span className="flex flex-wrap items-center gap-2">
          <input
            type="color"
            aria-label={t('wsPeople.levels.colour')}
            value={color}
            onChange={(event) => setColor(event.target.value)}
            className="h-(--control-md) w-11 shrink-0 cursor-pointer rounded-sm border border-border-control bg-raised p-1 outline-none focus-visible:shadow-focus max-[760px]:h-11"
          />
          <Input
            autoFocus
            maxLength={60}
            autoComplete="off"
            value={name}
            onChange={(event) => setName(event.target.value)}
            className="w-auto min-w-36 flex-1 max-[760px]:h-11"
          />
          <Button type="submit" variant="primary" loading={saving} className={touch}>
            {t('page.save')}
          </Button>
          <Button variant="ghost" className={touch} onClick={onDone}>
            {t('page.cancel')}
          </Button>
        </span>
      </FormField>
    </form>
  )
}

function AddLevel({ levels, onDone }: { levels: Level[]; onDone: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const places = placements(levels)
  const [name, setName] = useState('')
  const [rank, setRank] = useState(places[0]?.rank ?? 0)
  const [picked, setColor] = useState<string | null>(null)
  const [told, setTold] = useState(false)
  const place = places.find((one) => one.rank === rank) ?? places[0]
  // A new level starts with the colour of its neighbour.
  const neighbour = place && ('below' in place ? place.below : place.above)
  const color = picked ?? neighbour?.color ?? levels[0]!.color
  const trimmed = name.trim()

  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/levels', {
          params: { path: { workspace_id: workspace.id } },
          body: { name: trimmed, rank, color },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.levels(workspace.id) })
      notify({ title: t('wsPeople.levels.added', { name: trimmed }) })
      onDone()
    },
  })

  const where = (one: Placement) => {
    const nameOf = (level: Level) => levelName(level, tCommon)
    if (one.kind === 'top') return t('wsPeople.levels.top', { level: nameOf(one.below) })
    if (one.kind === 'bottom') return t('wsPeople.levels.bottom', { level: nameOf(one.above) })
    return t('wsPeople.levels.between', { below: nameOf(one.below), above: nameOf(one.above) })
  }

  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        setTold(true)
        if (trimmed && place) create.mutate()
      }}
    >
      <DialogHeader title={t('wsPeople.levels.add')} />
      <DialogBody className="space-y-4 text-fg">
        {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
        <FormField
          label={t('wsPeople.levels.called')}
          error={told && !trimmed ? t('wsPeople.levels.required') : undefined}
        >
          <Input
            autoFocus
            maxLength={60}
            autoComplete="off"
            placeholder={t('wsPeople.levels.example')}
            value={name}
            onChange={(event) => setName(event.target.value)}
            className="max-[760px]:h-11"
          />
        </FormField>
        <FormField label={t('wsPeople.levels.where')} help={t('wsPeople.levels.whereHelp')}>
          <Select value={rank} onChange={(event) => setRank(Number(event.target.value))}>
            {places.map((one) => (
              <option key={one.rank} value={one.rank}>
                {where(one)}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('wsPeople.levels.colour')}>
          <Input
            type="color"
            value={color}
            onChange={(event) => setColor(event.target.value)}
            className={hue}
          />
        </FormField>
        <p className="text-sm text-fg-muted">{t('wsPeople.levels.forever')}</p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="ghost" className={touch}>
            {t('page.cancel')}
          </Button>
        </DialogClose>
        <Button type="submit" variant="primary" loading={create.isPending} className={touch}>
          {t('wsPeople.levels.confirm')}
        </Button>
      </DialogFooter>
    </form>
  )
}
