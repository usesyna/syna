import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import {
  troubleNamed,
  troubleOf,
  useCheckServer,
  useLinkedServers,
  useLinkingOn,
  useLinkServer,
  useUnlinkServer,
  useUpdateServer,
} from '@/features/linked/api'
import type { LinkedServer } from '@/features/linked/api'
import { linkedPaths } from '@/features/linked/paths'
import { IconPicker } from '@/features/pages/IconPicker'
import { formatDate } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useSaveLine, useSearching } from '../lines/context'
import { Help, SaveField } from '../lines/controls'
import { ActionLine, Line, LineList, Section, Thing } from '../lines/Line'
import { joinNames } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import { Ask, LineFailed, touch } from './pieces'

/** The other Syna servers a person works on from this one. */
export default function ServersPage() {
  return (
    <SettingsPage page="you.servers">
      <Lines />
    </SettingsPage>
  )
}

function Lines() {
  const { t, i18n } = useTranslation('settings')
  const on = useLinkingOn()
  const admin = useMe().data?.user.is_instance_admin ?? false
  const servers = useLinkedServers()
  if (!on)
    return (
      <Section>
        <ActionLine
          id="you.addServer"
          value={t('youServers.off')}
          action={
            admin ? (
              <Button asChild className={touch}>
                <Link to={settingsPaths.server('links', 'server.linking')}>
                  {t('youServers.goServer')}
                </Link>
              </Button>
            ) : null
          }
        />
      </Section>
    )
  return (
    <>
      <Section>
        <Line id="you.addServer" value={t('youServers.add.value')}>
          <AddServer />
        </Line>
      </Section>
      <Section title={t('youServers.list.title')}>
        {servers.isError ? (
          <LineFailed id="you.servers" query={servers} />
        ) : servers.data?.length ? (
          <LineList
            id="you.servers"
            value={joinNames(
              servers.data.map((server) => server.name),
              i18n.language,
            )}
          >
            {servers.data.map((server) => (
              <ServerThing key={server.id} server={server} />
            ))}
          </LineList>
        ) : (
          <Line id="you.servers" value={servers.data && t('youServers.list.none')} fixed />
        )}
      </Section>
      <Return servers={servers.data} />
    </>
  )
}

function AddServer() {
  const { t } = useTranslation('settings')
  const { t: tLinked } = useTranslation('linked')
  const [address, setAddress] = useState('')
  const [empty, setEmpty] = useState(false)
  const link = useLinkServer()
  const trouble = link.error ? troubleOf(link.error) : null
  const error = empty
    ? t('youServers.add.required')
    : trouble === 'here'
      ? errorMessage(link.error)
      : trouble
        ? `${tLinked(`trouble.${trouble}.title`, { name: address.trim() })}. ${tLinked(`trouble.${trouble}.body`, { name: address.trim() })}`
        : undefined
  return (
    <form
      noValidate
      className="grid max-w-110 gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        setEmpty(!address.trim())
        if (address.trim()) link.mutate(address.trim())
      }}
    >
      <FormField label={t('youServers.add.label')} error={error}>
        <Input
          type="url"
          inputMode="url"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="syna.example.org"
          value={address}
          onChange={(event) => setAddress(event.target.value)}
        />
      </FormField>
      <Help>{t('youServers.add.help')}</Help>
      <Button
        type="submit"
        variant="primary"
        className={`justify-self-start ${touch}`}
        loading={link.isPending || link.isSuccess}
      >
        {t('youServers.add.action')}
      </Button>
    </form>
  )
}

function ServerThing({ server }: { server: LinkedServer }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tLinked } = useTranslation('linked')
  const notify = useToast()
  const id = `server:${server.id}`
  const { save, saving } = useSaveLine(id)
  const change = useUpdateServer(server.id)
  const check = useCheckServer()
  const link = useLinkServer()
  const [removing, setRemoving] = useState(false)
  const linked = server.state === 'linked'
  const facts = [
    [t('youServers.server.address'), server.origin],
    [t('youServers.server.account'), `${server.account_name}, ${server.account_email}`],
    [
      t('youServers.server.access'),
      t(
        server.read_only || !server.abilities.includes('edit_rows')
          ? 'youServers.server.reads'
          : 'youServers.server.writes',
      ),
    ],
    [t('youServers.server.since'), formatDate(server.linked_at, i18n.language)],
  ]
  const failed = (error: unknown) => {
    const trouble = troubleOf(error)
    notify({
      tone: 'error',
      title: tLinked(`trouble.${trouble}.title`, { name: server.name }),
      description:
        trouble === 'here'
          ? errorMessage(error)
          : tLinked(`trouble.${trouble}.body`, { name: server.name }),
    })
  }
  return (
    <>
      <Thing
        id={id}
        name={server.name}
        icon={<Avatar name={server.name} icon={server.icon} shape="square" decorative />}
        value={server.host}
        why={
          linked ? (
            t(server.read_only ? 'youServers.server.readOnly' : 'youServers.server.as', {
              email: server.account_email,
            })
          ) : (
            <span className="text-warning-text">
              {t(
                server.state === 'ended'
                  ? 'youServers.server.ended'
                  : 'youServers.server.notAllowed',
              )}
            </span>
          )
        }
      >
        <div className="grid gap-4">
          <SaveField
            label={t('youServers.server.name')}
            value={server.name}
            maxLength={80}
            autoComplete="off"
            help={t('youServers.server.name')}
            saving={saving}
            validate={(value) => (value ? null : t('youServers.server.nameRequired'))}
            onSave={(name) =>
              void save(() => change({ name }), {
                undo: () => change({ name: server.name }),
                keepOpen: true,
              })
            }
          />
          <div className="flex flex-wrap gap-2">
            <IconPicker
              value={server.icon}
              onChange={(icon) => void save(() => change({ icon }), { keepOpen: true })}
            >
              <Button size="sm" className={touch}>
                {t('youServers.server.chooseIcon')}
              </Button>
            </IconPicker>
            {server.icon ? (
              <Button
                size="sm"
                variant="ghost"
                className={touch}
                onClick={() => void save(() => change({ icon: null }), { keepOpen: true })}
              >
                {t('youServers.server.removeIcon')}
              </Button>
            ) : null}
          </div>
          <dl className="grid gap-x-5 text-sm min-[561px]:grid-cols-[auto_minmax(0,1fr)] min-[561px]:gap-y-1.5">
            {facts.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-fg-muted">{name}</dt>
                <dd className="wrap-anywhere max-[560px]:mb-2">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="flex flex-wrap items-center gap-2">
            {linked ? (
              <>
                <Button asChild size="sm" className={touch}>
                  <Link to={linkedPaths.home(server.id)}>{t('youServers.server.open')}</Link>
                </Button>
                <Button
                  size="sm"
                  className={touch}
                  loading={check.isPending}
                  onClick={() =>
                    check.mutate(server.id, {
                      onSuccess: () =>
                        notify({ title: t('youServers.server.checked', { name: server.name }) }),
                      onError: failed,
                    })
                  }
                >
                  {t('youServers.server.check')}
                </Button>
              </>
            ) : null}
            {server.state === 'ended' ? (
              <Button
                size="sm"
                variant="primary"
                className={touch}
                loading={link.isPending || link.isSuccess}
                onClick={() => link.mutate(server.origin, { onError: failed })}
              >
                {t('youServers.server.again')}
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              className={`text-danger-text ${touch}`}
              onClick={() => setRemoving(true)}
            >
              {t('youServers.server.remove')}
            </Button>
          </div>
        </div>
      </Thing>
      {removing ? <Remove server={server} onClose={() => setRemoving(false)} /> : null}
    </>
  )
}

function Remove({ server, onClose }: { server: LinkedServer; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const unlink = useUnlinkServer()
  return (
    <Ask
      open
      onOpenChange={(open) => {
        if (!open && !unlink.isPending) onClose()
      }}
      title={t('youServers.remove.title', { name: server.name })}
      confirmLabel={t('youServers.server.remove')}
      destructive
      pending={unlink.isPending}
      error={unlink.error}
      onConfirm={() =>
        unlink.mutate(server.id, {
          onSuccess: ({ told }) => {
            notify({
              title: t('youServers.remove.done', { name: server.name }),
              description: t(told ? 'youServers.remove.told' : 'youServers.remove.later'),
            })
            onClose()
          },
        })
      }
    >
      <p>{t('youServers.remove.body', { name: server.name, host: server.host })}</p>
    </Ask>
  )
}

/** Coming back from the other server: says once how it went, and clears the address. */
function Return({ servers }: { servers: LinkedServer[] | undefined }) {
  const { t } = useTranslation('settings')
  const { t: tLinked } = useTranslation('linked')
  const [params, setParams] = useSearchParams()
  const notify = useToast()
  const searching = useSearching()
  const said = useRef(false)
  const linked = params.get('linked')
  const error = params.get('link_error')
  useEffect(() => {
    if (searching || said.current || !(error || (linked && servers))) return
    said.current = true
    if (error) {
      const trouble = troubleNamed(error)
      notify({
        tone: 'error',
        title: tLinked(`trouble.${trouble}.title`, { name: t('pages.you.servers') }),
        description: tLinked(`trouble.${trouble}.body`, { name: t('pages.you.servers') }),
      })
    } else {
      const server = servers?.find((item) => item.id === linked)
      if (server) notify({ title: t('youServers.linked', { name: server.name }) })
    }
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        next.delete('linked')
        next.delete('link_error')
        return next
      },
      { replace: true },
    )
  }, [searching, linked, error, servers, notify, setParams, t, tLinked])
  return null
}
