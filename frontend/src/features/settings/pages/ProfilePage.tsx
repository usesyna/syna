import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { hasCapability, queryKeys, useInstance, useMe, useWorkspaces } from '@/api/hooks'
import type { User } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { PhotoSection } from '@/features/account/avatar/PhotoSection'
import { personalMemoryKey, PersonalMemorySection } from '@/features/account/PersonalMemorySection'
import { useMeetingLink } from '@/features/calls/api'
import { MeetingLinkSection } from '@/features/calls/MeetingLinkSection'
import { useGoogleAccount } from '@/features/google/api'
import { GoogleAccountSection } from '@/features/google/GoogleAccountSection'
import { useHiddenChecklists } from '@/features/home/dismissal'
import { RestoreChecklist } from '@/features/home/RestoreChecklist'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { SUPPORTED_LANGUAGES } from '@/i18n'
import type { Language } from '@/i18n'
import { cn } from '@/lib/cn'
import { settingsPaths } from '@/lib/paths'
import { applyTextSize, TEXT_SIZES } from '@/lib/textSize'
import type { TextSize } from '@/lib/textSize'
import { useTheme } from '@/lib/theme'
import type { ThemePreference, TransparencyPreference } from '@/lib/theme'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useSaveLine } from '../lines/context'
import { Choices, Help, SaveField } from '../lines/controls'
import { Advanced, Line, Section } from '../lines/Line'
import { joinNames, useLineName } from '../lines/names'
import { SettingsPage } from '../lines/SettingsPage'
import { PictureChoices } from '../lines/pictures'
import { WhoKnowsLine } from './profile/WhoKnowsLine'

const LANGUAGE_NAMES: Record<Language, string> = { en: 'English', it: 'Italiano' }

/** Saves something of the account and keeps the new account on screen. */
function useSaveMe() {
  const queryClient = useQueryClient()
  return async (body: Schemas['ProfileUpdate']) => {
    const me = await unwrap(api.PATCH('/api/v1/auth/me', { body }))
    queryClient.setQueryData(queryKeys.me, me)
  }
}

export default function ProfilePage() {
  const { t } = useTranslation('settings')
  const user = useMe().data!.user
  return (
    <SettingsPage page="you.profile">
      <Section title={t('youProfile.sections.others')}>
        <Line
          id="you.photo"
          value={
            <span className="flex items-center gap-2.5">
              <Avatar name={user.name} photo={user.avatar_url ?? null} size="sm" decorative />
              {t(user.avatar_url ? 'youProfile.photo.own' : 'youProfile.photo.initials')}
            </span>
          }
        >
          <PhotoSection user={user} />
        </Line>
        <NameLine user={user} />
        <Line
          id="you.address"
          fixed
          value={user.email}
          why={t(user.is_instance_admin ? 'youProfile.address.runs' : 'youProfile.address.fixed')}
        />
        <MeetingLinkLine />
      </Section>
      <Section title={t('youProfile.sections.syna')}>
        <ThemeLine />
        <TextSizeLine user={user} />
        <LanguageLine user={user} />
      </Section>
      <Section title={t('youProfile.sections.knows')}>
        <MemoriesLine userId={user.id} />
        <WhoKnowsLine />
      </Section>
      <Advanced>
        <GoogleLine />
        <TransparencyLine />
        <FirstStepsLine userId={user.id} />
        <ColoursLine admin={user.is_instance_admin} />
      </Advanced>
    </SettingsPage>
  )
}

function NameLine({ user }: { user: User }) {
  const { t } = useTranslation('settings')
  const name = useLineName()('you.name')
  const { save, saving } = useSaveLine('you.name')
  const saveMe = useSaveMe()
  return (
    <Line id="you.name" value={user.name}>
      <SaveField
        label={name}
        value={user.name}
        maxLength={120}
        autoComplete="name"
        help={t('youProfile.name.help')}
        validate={(value) => (value ? null : t('youProfile.name.required'))}
        saving={saving}
        onSave={(value) =>
          void save(() => saveMe({ name: value }), { undo: () => saveMe({ name: user.name }) })
        }
      />
    </Line>
  )
}

function MeetingLinkLine() {
  const { t } = useTranslation('settings')
  const link = useMeetingLink()
  const shown = link.data?.url?.replace(/^https:\/\//, '')
  return (
    <Line
      id="you.meetingLink"
      value={link.data ? shown || t('youProfile.meetingLink.none') : link.isError ? '' : undefined}
    >
      <div className="grid gap-3">
        <Help>{t('youProfile.meetingLink.help')}</Help>
        <MeetingLinkSection />
      </div>
    </Line>
  )
}

function useThemeName() {
  const { t } = useTranslation('settings')
  const phone = useMediaQuery(PHONE)
  return (theme: ThemePreference) =>
    t(`youProfile.theme.${theme === 'system' && phone ? 'phone' : theme}`)
}

function ThemeLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.theme')
  const { theme, setTheme } = useTheme()
  const { save } = useSaveLine('you.theme')
  const nameOf = useThemeName()
  return (
    <Line id="you.theme" value={nameOf(theme)}>
      <div className="grid gap-2.5">
        <PictureChoices<ThemePreference>
          label={label}
          value={theme}
          onChoose={(next) =>
            void save(async () => setTheme(next), { undo: async () => setTheme(theme) })
          }
          options={(['light', 'dark', 'system'] as const).map((value) => ({
            value,
            label: nameOf(value),
            picture: <ThemePicture theme={value} />,
          }))}
        />
        <Help>{t('youProfile.theme.help')}</Help>
      </div>
    </Line>
  )
}

/** A small Syna in one theme: the index on glass, the page on paper. */
function MiniSyna({ theme, className }: { theme: 'light' | 'dark'; className?: string }) {
  return (
    <span
      data-theme={theme}
      className={cn('absolute inset-0 flex gap-1 bg-canvas p-1.5', className)}
    >
      <span className="w-1/4 rounded-xs bg-secondary-soft" />
      <span className="grid flex-1 content-start gap-1 rounded-xs bg-surface p-1.5">
        <span className="h-1 w-3/5 rounded-full bg-fg" />
        <span className="h-1 w-4/5 rounded-full bg-fg-disabled" />
        <span className="h-1 w-2/3 rounded-full bg-fg-disabled" />
      </span>
    </span>
  )
}

function ThemePicture({ theme }: { theme: ThemePreference }) {
  if (theme !== 'system') return <MiniSyna theme={theme} />
  return (
    <>
      <MiniSyna theme="light" />
      <MiniSyna theme="dark" className="[clip-path:polygon(56%_0,100%_0,100%_100%,44%_100%)]" />
    </>
  )
}

function TextSizeLine({ user }: { user: User }) {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.textSize')
  const { save, saving } = useSaveLine('you.textSize')
  const saveMe = useSaveMe()
  const change = async (size: TextSize) => {
    applyTextSize(size)
    try {
      await saveMe({ text_size: size })
    } catch (error) {
      applyTextSize(user.text_size)
      throw error
    }
  }
  return (
    <Line id="you.textSize" value={t(`youProfile.textSize.${user.text_size}`)}>
      <PictureChoices
        label={label}
        value={String(user.text_size)}
        disabled={saving}
        onChoose={(next) =>
          void save(() => change(Number(next) as TextSize), { undo: () => change(user.text_size) })
        }
        options={TEXT_SIZES.map((size) => ({
          value: String(size),
          label: t(`youProfile.textSize.${size}`),
          picture: (
            <span
              className="absolute inset-0 grid place-items-center font-display font-semibold"
              style={{ fontSize: `${Math.round(size * 0.22)}px` }}
            >
              Aa
            </span>
          ),
        }))}
      />
    </Line>
  )
}

function LanguageLine({ user }: { user: User }) {
  const { i18n } = useTranslation('settings')
  const label = useLineName()('you.language')
  const { save, saving } = useSaveLine('you.language')
  const saveMe = useSaveMe()
  const current = (user.language ?? i18n.resolvedLanguage ?? 'en') as Language
  const change = async (language: Language) => {
    void i18n.changeLanguage(language)
    try {
      await saveMe({ language })
    } catch (error) {
      void i18n.changeLanguage(current)
      throw error
    }
  }
  return (
    <Line id="you.language" value={LANGUAGE_NAMES[current] ?? LANGUAGE_NAMES.en}>
      <Choices<Language>
        label={label}
        value={current}
        disabled={saving}
        onChoose={(next) => void save(() => change(next), { undo: () => change(current) })}
        options={SUPPORTED_LANGUAGES.map((value) => ({
          value,
          label: <span lang={value}>{LANGUAGE_NAMES[value]}</span>,
        }))}
      />
    </Line>
  )
}

function MemoriesLine({ userId }: { userId: string }) {
  const { t } = useTranslation('settings')
  const reaches = useWorkspaces().some((workspace) => workspace.role !== 'guest')
  const entries = useQuery({
    queryKey: personalMemoryKey(userId),
    queryFn: () => unwrap(api.GET('/api/v1/me/memory')),
    enabled: reaches,
  })
  const count = entries.data?.length
  const value =
    count === undefined
      ? entries.isPending && reaches
        ? undefined
        : ''
      : count
        ? t('youProfile.memories.value', { count })
        : t('youProfile.memories.none')
  return (
    <Line id="you.memories" value={value}>
      <div className="grid gap-4">
        <PersonalMemorySection />
        <Help>{t('youProfile.memories.help')}</Help>
      </div>
    </Line>
  )
}

function GoogleLine() {
  const { t } = useTranslation('settings')
  const offered = hasCapability(useInstance().data, 'google_sign_in')
  const account = useGoogleAccount()
  if (!offered && !account.data?.connected) return null
  const value = account.data
    ? account.data.connected
      ? t(account.data.calendar ? 'youProfile.google.calendar' : 'youProfile.google.connected')
      : t('youProfile.google.none')
    : account.isError
      ? ''
      : undefined
  return (
    <Line id="you.google" value={value}>
      <GoogleAccountSection />
    </Line>
  )
}

function TransparencyLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('you.transparency')
  const { transparency, setTransparency } = useTheme()
  const { save } = useSaveLine('you.transparency')
  return (
    <Line id="you.transparency" value={t(`youProfile.transparency.${transparency}`)}>
      <Choices<TransparencyPreference>
        label={label}
        value={transparency}
        onChoose={(next) =>
          void save(async () => setTransparency(next), {
            undo: async () => setTransparency(transparency),
          })
        }
        options={[
          { value: 'system', label: t('youProfile.transparency.system') },
          {
            value: 'reduced',
            label: t('youProfile.transparency.reduced'),
            hint: t('youProfile.transparency.reducedHint'),
          },
        ]}
      />
    </Line>
  )
}

function FirstStepsLine({ userId }: { userId: string }) {
  const { t, i18n } = useTranslation('settings')
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces().filter((item) => item.role !== 'guest' && !item.is_sample)
  const hidden = useHiddenChecklists(
    userId,
    workspaces.map((item) => item.id),
  )
  const [started] = useState(hidden.length)
  const names = workspaces.filter((item) => hidden.includes(item.id)).map(label)
  if (!names.length)
    return (
      <Line
        id="you.firstSteps"
        fixed
        value={t(started ? 'youProfile.firstSteps.again' : 'youProfile.firstSteps.shown')}
      />
    )
  return (
    <Line
      id="you.firstSteps"
      value={t('youProfile.firstSteps.hidden', { workspaces: joinNames(names, i18n.language) })}
    >
      <RestoreChecklist />
    </Line>
  )
}

function ColoursLine({ admin }: { admin: boolean }) {
  const { t } = useTranslation('settings')
  const { t: tAdmin } = useTranslation('admin')
  const instance = useInstance().data
  return (
    <Line
      id="you.colours"
      fixed
      value={
        instance
          ? t('youProfile.colours.value', {
              palette: tAdmin(`appearance.palettes.${instance.palette}`),
              font: tAdmin(`appearance.fonts.${instance.font_pair}.name`),
            })
          : undefined
      }
      why={
        <>
          {t('youProfile.colours.why')}{' '}
          {admin ? (
            <Link
              to={settingsPaths.server('appearance')}
              className="font-semibold text-secondary-text underline-offset-3 hover:underline"
            >
              {t('youProfile.colours.open')}
            </Link>
          ) : null}
        </>
      }
    />
  )
}
