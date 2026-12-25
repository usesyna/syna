import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { isAdminRole } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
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
import {
  useDeleteMentionGroup,
  useMentionGroups,
  useSaveMentionGroup,
} from '@/features/conversations/groups'
import type { MentionGroup } from '@/features/conversations/groups'
import { PeoplePicker } from '@/features/conversations/manage/PeoplePicker'
import { usePeopleDirectory } from '@/features/conversations/people'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { Ask, Item, Items, LineFailed, touch } from '../pieces'

/** Who `@design` and the like reach. Everyone reads them, who manages the workspace edits. */
export function GroupsLine() {
  const { t, i18n } = useTranslation('settings')
  const { t: tChat } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const groups = useMentionGroups()
  const people = usePeopleDirectory()
  const manages = isAdminRole(workspace.role)
  const [editing, setEditing] = useState<MentionGroup | 'new' | null>(null)
  if (groups.isError) return <LineFailed id="ws.groups" query={groups} />
  const list = groups.data
  const value = !list
    ? undefined
    : list.length
      ? joinNames(
          list.map((group) => `@${group.name}`),
          i18n.language,
        )
      : t('wsChat.groups.none')
  // For who only reads there is something to open only when there is a group.
  const opens = manages || Boolean(list?.length)
  return (
    <>
      <Line id="ws.groups" value={value} readable={opens}>
        {opens ? (
          <div className="grid gap-3">
            {list?.length ? (
              <Items>
                {list.map((group) => (
                  <Item
                    key={group.id}
                    title={<span className="font-semibold">@{group.name}</span>}
                    sub={
                      joinNames(
                        group.member_ids.map((id) => people.name(id) ?? tChat('people.someone')),
                        i18n.language,
                      ) || tChat('groups.nobody')
                    }
                    end={
                      manages ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className={touch}
                          aria-label={tChat('groups.editNamed', { name: group.name })}
                          onClick={() => setEditing(group)}
                        >
                          {t('wsChat.groups.edit')}
                        </Button>
                      ) : null
                    }
                  />
                ))}
              </Items>
            ) : null}
            {manages ? (
              <Button className={`justify-self-start ${touch}`} onClick={() => setEditing('new')}>
                <Plus aria-hidden />
                {t('wsChat.groups.create')}
              </Button>
            ) : null}
            <Help>
              {t('wsChat.groups.help', {
                group: list?.[0]?.name ?? t('wsChat.groups.example'),
              })}{' '}
              {t('wsChat.groups.reach')}
            </Help>
          </div>
        ) : null}
      </Line>
      {editing ? (
        <GroupDialog group={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      ) : null}
    </>
  )
}

/** A group as a save sends it, or says it was. */
const membersOf = ({ name, member_ids }: MentionGroup) => ({ name, member_ids })

function GroupDialog({ group, onClose }: { group: MentionGroup | null; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const { t: tChat } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const notify = useToast()
  const save = useSaveMentionGroup(workspace.id, group?.id ?? null)
  const remove = useDeleteMentionGroup(workspace.id)
  const [name, setName] = useState(group?.name ?? '')
  const [chosen, setChosen] = useState<string[]>(group?.member_ids ?? [])
  const [touched, setTouched] = useState(false)
  const [deleting, setDeleting] = useState(false)
  // People often write the sign too: it is not part of the name.
  const word = name.trim().replace(/^@/, '')
  const problem = !word
    ? t('wsChat.groups.nameRequired')
    : /\s/.test(word)
      ? t('wsChat.groups.oneWord')
      : null

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (problem || save.isPending) return
    save.mutate(
      { name: word, member_ids: chosen, before: group && membersOf(group) },
      {
        onSuccess: (saved) => {
          onClose()
          notify(
            group
              ? {
                  title: t('wsChat.groups.saved'),
                  action: {
                    label: t('page.undo'),
                    onClick: () =>
                      void save
                        .mutateAsync({ ...membersOf(group), before: membersOf(saved) })
                        .catch((error: unknown) =>
                          notify({ tone: 'error', title: errorMessage(error) }),
                        ),
                  },
                }
              : { title: t('wsChat.groups.created', { group: saved.name }) },
          )
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <DialogHeader
          title={
            group ? t('wsChat.groups.title', { group: group.name }) : t('wsChat.groups.create')
          }
        />
        <form onSubmit={submit} noValidate>
          <DialogBody className="grid gap-4 space-y-0 text-fg">
            {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
            <FormField
              label={t('wsChat.groups.name')}
              help={tChat('groups.nameHelp')}
              error={touched ? problem : null}
            >
              <Input
                autoFocus={!group}
                value={name}
                maxLength={48}
                autoComplete="off"
                placeholder={t('wsChat.groups.namePlaceholder')}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <div className="grid gap-1.5">
              <p className="text-sm font-semibold">
                {t('wsChat.groups.people')}{' '}
                <span className="font-regular text-fg-subtle">
                  {tChat('groups.people', { count: chosen.length })}
                </span>
              </p>
              <PeoplePicker
                people={people}
                selected={chosen}
                autoFocus={false}
                label={tChat('groups.choose')}
                onToggle={(id) =>
                  setChosen(
                    chosen.includes(id) ? chosen.filter((item) => item !== id) : [...chosen, id],
                  )
                }
              />
            </div>
          </DialogBody>
          <DialogFooter>
            {group ? (
              <Button
                variant="ghost"
                className={`mr-auto text-danger-text ${touch}`}
                onClick={() => setDeleting(true)}
              >
                {t('wsChat.groups.delete')}
              </Button>
            ) : null}
            <DialogClose asChild>
              <Button variant="ghost" className={touch}>
                {t('page.cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" className={touch} loading={save.isPending}>
              {group ? t('page.save') : t('wsChat.groups.create')}
            </Button>
          </DialogFooter>
        </form>
        {group ? (
          <Ask
            open={deleting}
            onOpenChange={setDeleting}
            title={t('wsChat.groups.deleteTitle', { group: group.name })}
            confirmLabel={t('wsChat.groups.deleteConfirm')}
            destructive
            pending={remove.isPending}
            error={remove.error}
            onConfirm={() =>
              remove.mutate(group.id, {
                onSuccess: () => {
                  onClose()
                  notify({ title: t('wsChat.groups.deleted') })
                },
              })
            }
          >
            <p>{t('wsChat.groups.deleteBody')}</p>
          </Ask>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
