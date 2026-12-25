// Avelis UI v6 组件库统一出口。样式令牌见 src/styles/tw-theme.css；组件层 CSS 见 ./ui.css。
// 图表轻量件（Sparkline / KpiCard / ChartFrame）同步由此导出，也可直接从 ./chart 按需引入（不依赖 ECharts）。

export { cn, twMerge, variants, focusRing, type ClassValue } from "./cn";
export { PortalRoot } from "./PortalRoot";

export { Button, IconButton, buttonClass, type ButtonProps, type IconButtonProps, type ButtonVariant, type ButtonSize } from "./Button";
export { Spinner, type SpinnerProps } from "./Spinner";

export {
  Field, Input, Textarea, useFieldControl, useFieldContext, controlFrame, CONTROL_HEIGHT,
  type FieldProps, type InputProps, type TextareaProps, type ControlSize,
} from "./Field";
export { Select, SelectContent, SelectItem, type SelectProps, type SelectOption, type SelectGroup, type SelectItemProps } from "./Select";
export {
  DateRange, RangeCalendar, defaultDateRangePresets, toIsoDate, parseIsoDate,
  type DateRangeProps, type DateRangeValue, type DateRangePreset, type RangeCalendarProps,
} from "./DateRange";
export { Checkbox, Switch, type CheckboxProps, type SwitchProps } from "./Checkbox";
export {
  Segmented, Tabs, TabsList, TabsTrigger, TabsContent,
  type SegmentedProps, type SegmentedOption, type TabsProps, type TabsTriggerProps,
} from "./Tabs";

export { Badge, StatusDot, Kbd, type BadgeProps, type StatusDotProps, type KbdProps, type Tone, type BadgeAppearance } from "./Badge";
export { Notice, type NoticeProps, type NoticeTone } from "./Notice";
export { ToastProvider, useToast, type ToastOptions, type ToastApi, type ToastProviderProps } from "./Toast";
export { Skeleton, type SkeletonProps } from "./Skeleton";
export { EmptyState, DataState, type EmptyStateProps, type DataStateProps, type DataStateStatus } from "./EmptyState";

export {
  Dialog, DialogRoot, DialogTrigger, DialogClose, DialogContent, DialogHeader, DialogBody, DialogFooter,
  ConfirmDialog, Drawer,
  type DialogProps, type DialogContentProps, type DialogSize, type ConfirmDialogProps, type DrawerProps,
} from "./Dialog";
export {
  Popover, PopoverRoot, PopoverTrigger, PopoverAnchor, PopoverClose, PopoverContent,
  HoverCard, HoverCardRoot, HoverCardTrigger, HoverCardContent, floatingSurface,
  type PopoverProps, type PopoverContentProps, type HoverCardProps, type HoverCardContentProps,
} from "./Popover";
export {
  DropdownMenu, DropdownMenuRoot, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuCheckboxItem,
  DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuGroup,
  DropdownMenuSub, DropdownMenuSubTrigger, DropdownMenuSubContent,
  type DropdownMenuProps, type DropdownMenuItemProps, type DropdownMenuAction,
} from "./DropdownMenu";
export { Tooltip, TooltipProvider, TooltipContent, type TooltipProps, type TooltipContentProps } from "./Tooltip";

export {
  Table, THead, TBody, TFoot, Tr, Th, Td, nextSort,
  type TableProps, type TrProps, type ThProps, type TdProps, type TableDensity, type SortDirection,
} from "./Table";
export {
  Panel, PanelHeader, PanelBody, PanelFooter, PageHeader, FilterBar, Disclosure,
  type PanelProps, type PanelHeaderProps, type PanelBodyProps, type PageHeaderProps, type Crumb, type FilterBarProps, type DisclosureProps,
} from "./Layout";
export { SourceChip, type SourceChipProps, type SourceChipDetail } from "./SourceChip";
export {
  SqlBlock, DiffCode, CopyButton, tokenizeSql, diffLines,
  type SqlBlockProps, type DiffCodeProps, type CopyButtonProps, type DiffLine, type CodeToken,
} from "./Code";

export {
  Sparkline, KpiCard, ChartFrame, deltaTone, sparkGeometry,
  type SparklineProps, type SparklineTone, type KpiCardProps, type KpiDelta, type KpiTarget,
  type ChartFrameProps, type ChartFrameType, type DeltaTone, type KpiPolarity, type SparkGeometry,
  type BrushRange, type ChartEvent,
} from "./chart";
