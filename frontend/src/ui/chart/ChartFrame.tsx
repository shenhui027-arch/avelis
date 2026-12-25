// 图表外框：标题 + meta + 右侧操作区（图种切换、下载、全屏、说明插槽、自定义操作）+ 主体 + 页脚。
// 卡片样式：bg-surface、1px border-line-subtle、rounded-lg，静止无阴影。不依赖 src/ui 其余组件；
// 按钮文案默认取 en.json 已有的键，也可经 props 覆盖。
import { Download, Maximize2, Minimize2 } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { t } from "../../i18n";

export type ChartFrameType = { value: string; label: string; icon?: ReactNode };

export type ChartFrameProps = {
  title: ReactNode;
  /** 标题下的一行说明：时间范围、口径、更新时间等。 */
  meta?: ReactNode;
  titleAs?: "h2" | "h3" | "h4";
  /** 图种切换：给出 types 与 onTypeChange 时显示分段按钮。 */
  types?: readonly ChartFrameType[];
  type?: string;
  onTypeChange?: (value: string) => void;
  typeLabel?: string;
  onDownload?: () => void;
  downloadLabel?: string;
  /** true：用浏览器全屏 API 放大本卡片；函数：交给调用方处理（如打开放大查看的对话框）。 */
  fullscreen?: boolean | (() => void);
  fullscreenLabel?: string;
  exitFullscreenLabel?: string;
  /** 说明插槽（如口径说明的弹出层触发器），放在操作区。 */
  info?: ReactNode;
  /** 其他操作，排在内置按钮之前。 */
  actions?: ReactNode;
  footer?: ReactNode;
  children?: ReactNode;
  className?: string;
  bodyClassName?: string;
};

const ICON_BUTTON = "inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 "
  + "text-fg-tertiary hover:bg-raised hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-focus";

export function ChartFrame({
  title, meta, titleAs: Heading = "h3", types, type, onTypeChange, typeLabel, onDownload, downloadLabel,
  fullscreen, fullscreenLabel, exitFullscreenLabel, info, actions, footer, children, className, bodyClassName,
}: ChartFrameProps) {
  const root = useRef<HTMLElement>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    if (fullscreen !== true) return;
    const sync = () => setExpanded(document.fullscreenElement === root.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, [fullscreen]);

  const toggleFullscreen = () => {
    if (typeof fullscreen === "function") return fullscreen();
    if (document.fullscreenElement) void document.exitFullscreen?.();
    else void root.current?.requestFullscreen?.();
  };

  const showTypes = !!types && types.length > 1 && !!onTypeChange;
  const fullLabel = expanded ? exitFullscreenLabel ?? t("收起") : fullscreenLabel ?? t("放大查看");
  const hasActions = showTypes || !!onDownload || !!fullscreen || info != null || actions != null;

  return (
    <section
      ref={root}
      className={["flex min-w-0 flex-col rounded-lg border border-line-subtle bg-surface", expanded ? "h-full overflow-auto" : "",
        className].filter(Boolean).join(" ")}
    >
      <header className="flex items-start gap-3 px-4 pt-3">
        <div className="min-w-0 flex-1">
          <Heading className="m-0 truncate text-title text-fg">{title}</Heading>
          {meta ? <div className="mt-0.5 truncate text-caption text-fg-tertiary">{meta}</div> : null}
        </div>
        {hasActions ? (
          <div className="flex shrink-0 items-center gap-1">
            {actions}
            {showTypes ? (
              <div role="group" aria-label={typeLabel ?? t("切换图种")}
                className="mr-1 inline-flex items-center gap-0.5 rounded-md border border-line-subtle p-0.5">
                {types!.map((option) => {
                  const active = option.value === type;
                  return (
                    <button key={option.value} type="button" aria-pressed={active} title={option.label}
                      onClick={() => onTypeChange!(option.value)}
                      className={"inline-flex h-6 cursor-pointer items-center gap-1 rounded-sm border-0 px-2 text-caption "
                        + "focus-visible:outline-2 focus-visible:outline-focus "
                        + (active ? "bg-raised text-fg" : "bg-transparent text-fg-tertiary hover:text-fg")}>
                      {option.icon ?? null}
                      <span className={option.icon ? "sr-only" : undefined}>{option.label}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
            {info}
            {onDownload ? (
              <button type="button" className={ICON_BUTTON} onClick={onDownload}
                title={downloadLabel ?? t("下载图片")} aria-label={downloadLabel ?? t("下载图片")}>
                <Download aria-hidden size={15} />
              </button>
            ) : null}
            {fullscreen ? (
              <button type="button" className={ICON_BUTTON} onClick={toggleFullscreen} title={fullLabel} aria-label={fullLabel}
                aria-pressed={fullscreen === true ? expanded : undefined}>
                {expanded ? <Minimize2 aria-hidden size={15} /> : <Maximize2 aria-hidden size={15} />}
              </button>
            ) : null}
          </div>
        ) : null}
      </header>
      <div className={["min-h-0 flex-1 px-4 py-3", bodyClassName].filter(Boolean).join(" ")}>{children}</div>
      {footer ? <footer className="border-t border-line-subtle px-4 py-2 text-caption text-fg-tertiary">{footer}</footer> : null}
    </section>
  );
}

export default ChartFrame;
