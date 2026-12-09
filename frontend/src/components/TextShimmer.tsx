// 移植自 DeepSeek Harness（packages/client/ui-primitives/src/client/TextShimmer.tsx 与 DisclosureRow.tsx，提交 da0d984）。
// 改动：CSS Modules 改为全局 av-* 类名、去掉 clsx 依赖、图标换成本项目的 Icon、颜色走 tokens.css。
//
// MIT License
//
// Copyright (c) 2026 DeepSeek
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.
import { createContext, memo, useContext, type KeyboardEvent, type ReactNode } from "react";

import { Icon } from "./Icon";

const cx = (...names: (string | false | null | undefined)[]) => names.filter(Boolean).join(" ");

const DecorativeCopy = createContext<boolean | undefined>(undefined);
/** 装饰副本设为 inert：React 19 把空串当 false，用非空串。 */
const INERT: object = { inert: "inert" };

function TextContent({ children, className }: { children: ReactNode; className?: string }) {
  const decorative = useContext(DecorativeCopy);
  const generated = decorative === true && typeof children === "string";
  return (
    <span className={cx("av-tshimmer__text", className)} data-shimmer-text={generated ? children : undefined}>
      {generated ? null : children}
    </span>
  );
}

/** 进行中的文字：一道光从左扫到右；真实文字保持可选可读，光扫是 inert 的装饰副本。嵌套实例共用外层的动画。 */
export const TextShimmer = memo(function TextShimmer({ children, active = false, className, contentClassName }: {
  children: ReactNode; active?: boolean; className?: string; contentClassName?: string;
}) {
  const decorative = useContext(DecorativeCopy);
  if (decorative !== undefined) return <TextContent className={className}>{children}</TextContent>;
  const content = typeof children === "string" ? <TextContent>{children}</TextContent> : children;
  return (
    <span className={cx("av-tshimmer", className)} data-shimmer={active || undefined}>
      <DecorativeCopy.Provider value={false}>
        <span className={cx("av-tshimmer__content", contentClassName)}>{content}</span>
      </DecorativeCopy.Provider>
      {active && (
        <span className="av-tshimmer__decoration" aria-hidden="true" {...INERT}>
          <span className="av-tshimmer__sweep">
            <DecorativeCopy.Provider value>
              <span className={cx("av-tshimmer__content", "av-tshimmer__highlight", contentClassName)}>{content}</span>
            </DecorativeCopy.Provider>
          </span>
        </span>
      )}
    </span>
  );
});

/** 过程行：16px 图标位 + 13/24 标题 + 小圆点 + 截断摘要；悬停时图标换成箭头，展开后显示向上箭头。 */
export const DisclosureRow = memo(function DisclosureRow({
  icon, title, open, expandable, onToggle, running = false, tone, collapsedContent, accessory, children, className,
}: {
  icon: ReactNode; title: string; open: boolean; expandable: boolean; onToggle: () => void; running?: boolean;
  tone?: "bad" | "skip"; collapsedContent?: ReactNode; accessory?: ReactNode; children?: ReactNode; className?: string;
}) {
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!expandable || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    onToggle();
  };
  const leading = open && expandable ? <Icon name="chevron" small />
    : expandable ? <><span className="av-drow__idle">{icon}</span><span className="av-drow__hover"><Icon name="chevron" small /></span></>
      : icon;
  return (
    <div className={cx("av-drow", className)} data-open={open || undefined} data-tone={tone}>
      <div className="av-drow__header" data-has-accessory={accessory ? true : undefined}>
        <div className="av-drow__row" data-expandable={expandable || undefined} role={expandable ? "button" : undefined}
          tabIndex={expandable ? 0 : undefined} aria-expanded={expandable ? open : undefined}
          onClick={expandable ? onToggle : undefined} onKeyDown={expandable ? onKey : undefined}>
          <span className="av-drow__leading">{leading}</span>
          <TextShimmer active={running} className="av-drow__content">
            <TextShimmer className="av-drow__title">{title}</TextShimmer>
            {!open && collapsedContent}
          </TextShimmer>
        </div>
        {accessory}
      </div>
      {open && children}
    </div>
  );
});
