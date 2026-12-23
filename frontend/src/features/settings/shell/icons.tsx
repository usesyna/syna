import {
  Activity,
  BarChart3,
  BookOpen,
  Bell,
  Bot,
  Eye,
  FileText,
  FolderArchive,
  Globe,
  Grid2X2,
  History,
  Inbox,
  KeyRound,
  Lightbulb,
  LogIn,
  MessageCircle,
  MessageSquareText,
  Palette,
  Plug,
  Settings,
  ShieldCheck,
  ShieldHalf,
  Smile,
  UsersRound,
  Sun,
  UserRound,
  Users,
  Video,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Scope } from './registry'

const YOU: Record<string, LucideIcon> = {
  profile: UserRound,
  appearance: Sun,
  notifications: Bell,
  security: ShieldCheck,
  tokens: KeyRound,
  capture: Inbox,
}

const WORKSPACE: Record<string, LucideIcon> = {
  general: Settings,
  people: Users,
  access: Eye,
  levels: ShieldHalf,
  models: Lightbulb,
  pages: FileText,
  sharing: Globe,
  data: FolderArchive,
  calls: Video,
  emoji: Smile,
  groups: UsersRound,
  bots: Bot,
  activity: History,
}

const SERVER: Record<string, LucideIcon> = {
  users: Users,
  'sign-in': LogIn,
  appearance: Palette,
  ask: MessageCircle,
  agents: BookOpen,
  sources: Plug,
  status: Activity,
  usage: BarChart3,
  workspaces: Grid2X2,
  activity: History,
  feedback: MessageSquareText,
}

const BY_SCOPE: Record<Scope, Record<string, LucideIcon>> = {
  you: YOU,
  workspace: WORKSPACE,
  project: {},
  server: SERVER,
}

/** The icon of a page of Settings, the same in the navigation and in the search. */
export function SectionIcon({
  scope,
  section,
  className,
}: {
  scope: Scope
  section?: string
  className?: string
}) {
  const Icon = (section && BY_SCOPE[scope][section]) || Settings
  return <Icon aria-hidden className={className} />
}
