import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Textarea } from '@/components/ui/Input'
import { useInstanceSettings } from '@/features/admin/api'
import type { InstanceSettings } from '@/features/admin/api'
import { useSaveLine } from '../lines/context'
import { Choices, Help } from '../lines/controls'
import { Line, Section, SwitchLine } from '../lines/Line'
import { useLineName } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import { hostsIn, wrongHost } from './hosts'
import { useChangeInstance } from './instance'
import { Ask, LineFailed, touch } from './pieces'

type Linking = InstanceSettings['linking']

/** Linking this server with others: the two directions are separate, and off to begin with. */
export default function ServerLinksPage() {
  return (
    <SettingsPage page="server.links">
      <Section>
        <LinkingLine />
        <AcceptLine />
      </Section>
    </SettingsPage>
  )
}

function LinkingLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('server.linking')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save, saving } = useSaveLine('server.linking')
  // "Only the ones I list" needs its list before it can be saved.
  const [listing, setListing] = useState(false)
  const [stopping, setStopping] = useState(false)
  if (settings.isError) return <LineFailed id="server.linking" query={settings} />
  const { linking, linking_hosts: hosts } = settings.data ?? {}
  // No undo: what ends does not come back.
  const store = (changes: Partial<InstanceSettings>) => void save(() => change(changes))
  const choose = (next: Linking) => {
    setListing(next === 'hosts')
    if (next === 'off') setStopping(true)
    else if (next === 'everyone') store({ linking: next })
  }
  return (
    <>
      <Line
        id="server.linking"
        value={
          linking &&
          (linking === 'hosts'
            ? t('serverLinks.linking.value', { count: hosts?.length ?? 0 })
            : t(`serverLinks.linking.${linking}`))
        }
      >
        {linking ? (
          <div className="grid gap-4">
            <Help>{t('serverLinks.linking.help')}</Help>
            <Choices<Linking>
              label={label}
              value={listing ? 'hosts' : linking}
              disabled={saving}
              onChoose={choose}
              options={(['off', 'everyone', 'hosts'] as const).map((value) => ({
                value,
                label: t(`serverLinks.linking.${value}`),
                hint: t(`serverLinks.linking.${value}Hint`),
              }))}
            />
            {listing || linking === 'hosts' ? (
              <Hosts
                hosts={hosts ?? []}
                saving={saving}
                onSave={(next) => store({ linking: 'hosts', linking_hosts: next })}
              />
            ) : null}
          </div>
        ) : null}
      </Line>
      <Ask
        open={stopping}
        onOpenChange={setStopping}
        title={t('serverLinks.linking.stop')}
        confirmLabel={t('serverLinks.linking.stopConfirm')}
        destructive
        onConfirm={() => {
          setStopping(false)
          store({ linking: 'off' })
        }}
      >
        <p>{t('serverLinks.linking.stopBody')}</p>
      </Ask>
    </>
  )
}

function Hosts({
  hosts,
  saving,
  onSave,
}: {
  hosts: string[]
  saving: boolean
  onSave: (hosts: string[]) => void
}) {
  const { t } = useTranslation('settings')
  const [text, setText] = useState(hosts.join('\n'))
  const [error, setError] = useState<string>()
  return (
    <form
      className="grid max-w-110 justify-items-start gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        const listed = hostsIn(text)
        const wrong = wrongHost(listed)
        if (!listed.length) return setError(t('serverLinks.linking.required'))
        if (wrong) return setError(t('serverLinks.linking.invalid', { host: wrong }))
        setError(undefined)
        onSave(listed)
      }}
    >
      <div className="w-full">
        <FormField
          label={t('serverLinks.linking.list')}
          help={t('serverLinks.linking.listHelp')}
          error={error}
        >
          <Textarea
            rows={4}
            spellCheck={false}
            autoCapitalize="none"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </FormField>
      </div>
      <Button type="submit" variant="primary" loading={saving} className={touch}>
        {t('serverLinks.linking.save')}
      </Button>
    </form>
  )
}

function AcceptLine() {
  const { t } = useTranslation('settings')
  const settings = useInstanceSettings()
  const change = useChangeInstance()
  const { save } = useSaveLine('server.acceptLinks')
  const [asking, setAsking] = useState(false)
  if (settings.isError) return <LineFailed id="server.acceptLinks" query={settings} />
  const on = settings.data?.accept_links
  const store = (next: boolean) => void save(() => change({ accept_links: next }))
  return (
    <>
      <SwitchLine
        id="server.acceptLinks"
        value={on === undefined ? undefined : t(`serverLinks.accept.${on ? 'on' : 'off'}`)}
        why={t('serverLinks.accept.why')}
        checked={Boolean(on)}
        disabled={on === undefined}
        onCheckedChange={(next) => (next ? store(true) : setAsking(true))}
      />
      <Ask
        open={asking}
        onOpenChange={setAsking}
        title={t('serverLinks.accept.title')}
        confirmLabel={t('serverLinks.accept.confirm')}
        destructive
        onConfirm={() => {
          setAsking(false)
          store(false)
        }}
      >
        <p>{t('serverLinks.accept.body')}</p>
      </Ask>
    </>
  )
}
