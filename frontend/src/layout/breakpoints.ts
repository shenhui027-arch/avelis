// 界面断点：与 DESIGN.md 的 Layout 一节一致。CSS 媒体查询只用这几档的 max-width（宽度减 1）。
export const BREAKPOINTS = { mobile: 768, tablet: 1024, desktop: 1280 } as const;

export const MEDIA = {
  /** 手机：侧栏改为抽屉，页面单列 */
  mobile: `(max-width: ${BREAKPOINTS.mobile - 1}px)`,
  /** 平板：侧栏收起为图标栏，分栏改为上下堆叠 */
  tablet: `(max-width: ${BREAKPOINTS.tablet - 1}px)`,
  /** 窄桌面：三栏布局收掉一栏 */
  desktop: `(max-width: ${BREAKPOINTS.desktop - 1}px)`,
} as const;
