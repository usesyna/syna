import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useBlocks } from '@/features/blocks/api'
import { useUnblock } from '@/features/blocks/Blocking'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Item, Items, LineFailed, touch } from '../pieces'

/** The people the person blocked, and taking a block away. */
export function BlockedLine() {
  const { t, i18n } = useTranslation('settings')
  const { t: tBlocks } = useTranslation('blocks')
  const blocks = useBlocks()
  const { unblock, isPending } = useUnblock()
  if (blocks.isError) return <LineFailed id="you.blocked" query={blocks} />
  const list = blocks.data
  return (
    <Line
      id="you.blocked"
      value={
        !list
          ? undefined
          : list.length
            ? joinNames(
                list.map((person) => person.name),
                i18n.language,
              )
            : t('youSecurity.blocked.none')
      }
    >
      {list ? (
        <div className="grid gap-3">
          {list.length ? (
            <Items>
              {list.map((person) => (
                <Item
                  key={person.user_id}
                  title={
                    <span className="flex min-w-0 items-center gap-2">
                      <Avatar name={person.name} userId={person.user_id} size="sm" decorative />
                      <span className="min-w-0 truncate">{person.name}</span>
                    </span>
                  }
                  end={
                    <Button
                      size="sm"
                      className={touch}
                      disabled={isPending}
                      aria-label={tBlocks('unblockNamed', { name: person.name })}
                      onClick={() => unblock({ id: person.user_id, name: person.name })}
                    >
                      {tBlocks('unblock')}
                    </Button>
                  }
                />
              ))}
            </Items>
          ) : null}
          <Help>{t('youSecurity.blocked.help')}</Help>
        </div>
      ) : null}
    </Line>
  )
}
