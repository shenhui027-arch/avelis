// Avelis UI 图标：统一用 Lucide（ISC 许可），16px、描边 2、圆角端点，颜色随 currentColor。
// 只在这里显式命名导入（不要 import * 或按名字动态取，否则会把整套图标打进包里）；
// 页面一律写 <Icon name="…" />，名字是 Avelis 的语义名，下面的表把它映射到具体图形。
import {
  Activity, AlignLeft, Archive, ArrowDown, ArrowRight, ArrowUp, ArrowUpDown, BadgeCheck, Ban, Bell, Blocks, BookOpen, Bot, Boxes,
  Brain, Calendar, CalendarClock, ChartArea, ChartColumn, ChartLine, ChartPie, ChartScatter, Check, ChevronDown, ChevronLeft,
  ChevronRight, ChevronUp, CircleCheck, CircleDot, CircleHelp, CircleX, Clipboard, ClipboardList, Clock, Code, Columns3, Command,
  Copy, CornerDownLeft, Cpu, Database, Download, Ellipsis, ExternalLink, Eye, EyeOff, FileCode, FileDiff, FileText, Filter,
  Fingerprint, Flag, Folder, Funnel, Gauge, GitBranch, GitCompareArrows, GitMerge, Globe, GripVertical, Hash, Heading, History,
  House, Info, KeyRound, Layers, LayoutDashboard, LayoutGrid, LibraryBig, Lightbulb, Link, Link2, List, ListChecks, LoaderCircle,
  Lock, LogOut, Mail, Maximize2, Menu, MessageSquareText, MessagesSquare, Minimize2, Minus, Moon, Network, Palette, PanelLeft,
  PanelRight, PanelsTopLeft, Paperclip, Pause, Pencil, Pin, Play, Plug, Plus, Quote, RefreshCw, Repeat, Rows3, Scan, ScanSearch,
  Search, SendHorizontal, SeparatorHorizontal, Server, Settings, Share2, Shield, ShieldCheck, Sigma, Sparkles, Square,
  SquareTerminal, Star, Sun, Table, TableProperties, Tag, Target, ThumbsDown, ThumbsUp, Timer, Trash2, TrendingDown, TrendingUp,
  TriangleAlert, Unlink, Upload, User, Users, Webhook, WandSparkles, Workflow, X, ZoomIn, ZoomOut, type LucideIcon,
} from "lucide-react";

const ICONS = {
  // 导航与模块
  home: House, ask: MessageSquareText, chat: MessagesSquare, chart: ChartColumn, lineage: Workflow, catalog: LibraryBig,
  change: GitCompareArrows, skill: Blocks, settings: Settings, experience: Lightbulb, schedule: CalendarClock, dashboard: LayoutDashboard,
  // 操作
  plus: Plus, refresh: RefreshCw, more: Ellipsis, archive: Archive, edit: Pencil, copy: Copy, trash: Trash2, upload: Upload,
  download: Download, share: Share2, send: SendHorizontal, play: Play, pause: Pause, stop: Square, search: Search, filter: Funnel,
  filterAlt: Filter, sort: ArrowUpDown, expand: Maximize2, collapse: Minimize2, fit: Scan, zoomin: ZoomIn, zoomout: ZoomOut,
  close: X, check: Check, minus: Minus, pin: Pin, star: Star, external: ExternalLink, link: Link, link2: Link2, unlink: Unlink,
  attach: Paperclip, logout: LogOut, enter: CornerDownLeft, command: Command, drag: GripVertical, repeat: Repeat,
  // 方向
  chevron: ChevronDown, chevronDown: ChevronDown, chevronUp: ChevronUp, chevronRight: ChevronRight, back: ChevronLeft,
  arrow: ArrowRight, arrowUp: ArrowUp, arrowDown: ArrowDown, trendUp: TrendingUp, trendDown: TrendingDown,
  // 状态与提示
  info: Info, alert: TriangleAlert, success: CircleCheck, error: CircleX, help: CircleHelp, ban: Ban, dot: CircleDot,
  loading: LoaderCircle, bell: Bell, flag: Flag, verified: BadgeCheck,
  // 时间
  calendar: Calendar, clock: Clock, timer: Timer, history: History,
  // 数据与治理
  db: Database, table: Table, tableProps: TableProperties, column: Columns3, rows: Rows3, metric: Sigma, domain: Boxes,
  version: Tag, tag: Tag, lock: Lock, key: KeyRound, shield: Shield, shieldCheck: ShieldCheck, pii: Fingerprint, mask: EyeOff,
  source: Quote, audit: ClipboardList, checklist: ListChecks, diff: FileDiff, merge: GitMerge, branch: GitBranch, network: Network,
  layers: Layers, sql: FileCode, code: Code, terminal: SquareTerminal, server: Server, plug: Plug, webhook: Webhook, chip: Cpu,
  hash: Hash, gauge: Gauge, activity: Activity, target: Target, inspect: ScanSearch,
  // 图表与视图
  analysis: ChartLine, area: ChartArea, pie: ChartPie, scatter: ChartScatter, view: PanelsTopLeft, grid: LayoutGrid, list: List,
  sidebar: PanelLeft, inspector: PanelRight, menu: Menu,
  // 内容
  heading: Heading, divider: SeparatorHorizontal, text: AlignLeft, file: FileText, folder: Folder, clipboard: Clipboard,
  book: BookOpen,
  // AI
  sparkle: Sparkles, bot: Bot, brain: Brain, wand: WandSparkles,
  // 账号与界面
  users: Users, user: User, mail: Mail, globe: Globe, palette: Palette, eye: Eye, eyeOff: EyeOff, sun: Sun, moon: Moon,
  thumbUp: ThumbsUp, thumbDown: ThumbsDown,
} satisfies Record<string, LucideIcon>;

export type IconName = keyof typeof ICONS;

export function Icon({ name, small, title, className }: { name: IconName | (string & {}); small?: boolean; title?: string; className?: string }) {
  const Glyph: LucideIcon | undefined = (ICONS as Record<string, LucideIcon>)[name];
  if (!Glyph && import.meta.env.DEV) console.error(`Icon: 未登记的图标名「${name}」，请在 components/Icon.tsx 的 ICONS 里加上`);
  const Svg = Glyph ?? CircleHelp;
  const cls = `${small ? "av-icon av-icon--sm" : "av-icon"}${className ? ` ${className}` : ""}`;
  return (
    <Svg className={cls} size={small ? 14 : 16} strokeWidth={2} aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined} aria-label={title}>
      {title ? <title>{title}</title> : null}
    </Svg>
  );
}

/** ⓘ 提示：解释收进提示里（全局提示层显示，见 Tooltip.tsx），不在页面上写说明段落。 */
export function Hint({ text }: { text: string }) {
  return (
    <span className="av-hint" data-tip={text} aria-label={text} role="img" tabIndex={0}>
      <Icon name="info" small />
    </span>
  );
}
