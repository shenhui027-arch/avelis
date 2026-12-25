import type { ReactNode } from "react";

/**
 * Radix 浮层 portal 到 body 后脱离了 .av-root，旧主题变量（字体、颜色、滚动条）不再继承。
 * 每个 Portal 内容都包一层 display:contents 的 av-root，不占盒子，只负责继承。
 */
export function PortalRoot({ children }: { children: ReactNode }) {
  return <div className="av-root avu-root contents">{children}</div>;
}
