/*
 * One filter for every database view in the page (layout in backend pages/document.py): dates
 * and a person. The block keeps what everyone starts from; a reader who chooses something else
 * changes it for themselves, until they save it for everyone.
 */
import { createReactBlockSpec, useBlockNoteEditor } from '@blocknote/react'
import { CalendarRange, UserRound } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Input, Select } from '@/components/ui/Input'
import { daySpan, PERIODS } from '@/features/databases/model/filters'
import { dayRange } from '@/features/databases/model/pageFilter'
import type { PageFilter } from '@/features/databases/model/pageFilter'
import type { PageEditor } from '@/features/pages/editor/schema'
import { useMembers } from '@/features/people/api'
import { memberLabel } from '@/features/people/rules'
import { useHost } from './parts'
import { useBlockUi } from './state'

interface BlockLike {
  id: string
  type: string
  props?: Record<string, unknown>
  children?: BlockLike[]
}

/** The first filter of the page, in reading order: the one its views follow. */
export function filterBlockOf(blocks: BlockLike[]): (PageFilter & { id: string }) | null {
  for (const block of blocks) {
    if (block.type === 'databaseFilter') {
      return {
        id: block.id,
        dates: String(block.props?.dates ?? ''),
        person: String(block.props?.person ?? ''),
      }
    }
    const inside = filterBlockOf(block.children ?? [])
    if (inside) return inside
  }
  return null
}

/** What the filter of the page around a block asks for now, for this reader. */
export function usePageFilter(): PageFilter | null {
  const editor = useBlockNoteEditor() as unknown as PageEditor
  const [block, setBlock] = useState(() => filterBlockOf(editor.document as BlockLike[]))
  useEffect(() => {
    const read = () => {
      const next = filterBlockOf(editor.document as BlockLike[])
      setBlock((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next))
    }
    read()
    return editor.onChange(read)
  }, [editor])
  const [ui] = useBlockUi(block?.id ?? '')
  return block ? (ui.pageFilter ?? block) : null
}

export const databaseFilterBlockSpec = createReactBlockSpec(
  {
    type: 'databaseFilter',
    propSchema: { dates: { default: '' }, person: { default: '' } },
    content: 'none',
  },
  {
    // The controls belong to the block: a click on them does not select it.
    meta: { selectable: false },
    render: function DatabaseFilterRender({ block, editor }) {
      return (
        <FilterBar
          blockId={block.id}
          saved={block.props}
          editable={editor.isEditable}
          onSave={(props) => editor.updateBlock(block, { type: 'databaseFilter', props })}
        />
      )
    },
    toExternalHTML: () => <p />,
  },
)

const today = () => new Date().toLocaleDateString('sv-SE')

export function FilterBar({
  blockId,
  saved,
  editable,
  onSave,
}: {
  blockId: string
  saved: PageFilter
  editable: boolean
  onSave: (filter: PageFilter) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tDb } = useTranslation('databases')
  const { workspace } = useHost()
  const me = useMe().data?.user
  const members =
    useMembers(workspace?.id ?? '', Boolean(workspace) && workspace?.kind !== 'personal').data ?? []
  const [ui, setUi] = useBlockUi(blockId)
  const now = ui.pageFilter ?? saved
  const changed = now.dates !== saved.dates || now.person !== saved.person
  const choose = (patch: Partial<PageFilter>) => {
    const next = { dates: now.dates, person: now.person, ...patch }
    const same = next.dates === saved.dates && next.person === saved.person
    setUi({ pageFilter: same ? null : next })
  }
  const days = dayRange(now.dates)
  const span = daySpan(now.dates)
  const spans = [7, 30, 90]
  const id = useId()
  const others = members.filter((member) => member.user_id !== me?.id)
  const unknown =
    now.person !== '' && now.person !== 'me' && !others.some((m) => m.user_id === now.person)

  return (
    <div
      role="group"
      aria-label={t('filter.label')}
      contentEditable={false}
      className="my-1 flex w-full flex-wrap items-center gap-x-4 gap-y-2 border-y border-border py-2"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <CalendarRange aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        <Select
          aria-label={t('filter.dates')}
          value={days ? 'days' : now.dates}
          onChange={(event) => {
            const next = event.target.value
            choose({ dates: next === 'days' ? `${today()}..${today()}` : next })
          }}
          className="h-8 w-44 text-sm"
        >
          <option value="">{t('filter.anyDate')}</option>
          {PERIODS.map((period) => (
            <option key={period} value={period}>
              {tDb(`periods.${period}`)}
            </option>
          ))}
          {spans.map((count) => (
            <option key={count} value={`past_${count}_days`}>
              {t('filter.past', { count })}
            </option>
          ))}
          {span && !(span.side === 'past' && spans.includes(span.days)) ? (
            <option value={now.dates}>
              {t(span.side === 'past' ? 'filter.past' : 'filter.next', { count: span.days })}
            </option>
          ) : null}
          <option value="days">{t('filter.days')}</option>
        </Select>
        {days ? (
          <span className="flex min-w-0 flex-wrap items-center gap-1.5">
            {([0, 1] as const).map((side) => (
              <Input
                key={side}
                id={`${id}-${side}`}
                type="date"
                required
                aria-label={t(side === 0 ? 'filter.from' : 'filter.to')}
                value={days[side]}
                onChange={(event) => {
                  const day = event.target.value
                  if (!day) return
                  // The other end follows, so that a range never ends before it starts.
                  const from = side === 0 ? day : days[0] > day ? day : days[0]
                  const to = side === 1 ? day : days[1] < day ? day : days[1]
                  choose({ dates: `${from}..${to}` })
                }}
                className="h-8 w-36 text-sm"
              />
            ))}
          </span>
        ) : null}
      </div>
      <div className="flex min-w-0 items-center gap-2">
        <UserRound aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        <Select
          aria-label={t('filter.person')}
          value={now.person}
          onChange={(event) => choose({ person: event.target.value })}
          className="h-8 w-44 text-sm"
        >
          <option value="">{t('filter.anyone')}</option>
          <option value="me">{tDb('filter.me')}</option>
          {others.map((member) => (
            <option key={member.user_id} value={member.user_id}>
              {memberLabel(member, members)}
            </option>
          ))}
          {unknown ? <option value={now.person}>{t('filter.someone')}</option> : null}
        </Select>
      </div>
      {changed ? (
        <span className="flex items-center gap-1 text-xs text-fg-subtle" role="status">
          {t('filter.onlyYou')}
          <Button size="xs" variant="ghost" onClick={() => setUi({ pageFilter: null })}>
            {t('filter.reset')}
          </Button>
          {editable ? (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => {
                onSave({ dates: now.dates, person: now.person })
                setUi({ pageFilter: null })
              }}
            >
              {t('filter.save')}
            </Button>
          ) : null}
        </span>
      ) : null}
    </div>
  )
}
