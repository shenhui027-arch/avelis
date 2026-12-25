import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactElement, type ReactNode } from "react";
import { cn } from "./cn";
import { PortalRoot } from "./PortalRoot";

/** 应用级 Provider（可选）：统一延迟与跳过延迟窗口。Tooltip 自带一层，不包也能用。 */
export const TooltipProvider = ({ delayDuration = 400, skipDelayDuration = 200, ...rest }: ComponentPropsWithoutRef<typeof TooltipPrimitive.Provider>) => (
  <TooltipPrimitive.Provider delayDuration={delayDuration} skipDelayDuration={skipDelayDuration} {...rest} />
);

export interface TooltipContentProps extends ComponentPropsWithoutRef<typeof TooltipPrimitive.Content> {
  size?: "sm" | "md";
}

export const TooltipContent = forwardRef<ElementRef<typeof TooltipPrimitive.Content>, TooltipContentProps>(
  function TooltipContent({ className, size = "sm", sideOffset = 6, collisionPadding = 8, children, ...rest }, ref) {
    return (
      <TooltipPrimitive.Portal>
        <PortalRoot>
          <TooltipPrimitive.Content
            ref={ref}
            sideOffset={sideOffset}
            collisionPadding={collisionPadding}
            className={cn(
              "avu-pop z-50 rounded-sm border border-line-subtle bg-overlay text-fg shadow-float",
              size === "sm" ? "max-w-64 px-2 py-1 text-caption" : "max-w-80 px-3 py-2 text-body-compact",
              className,
            )}
            {...rest}
          >
            {children}
          </TooltipPrimitive.Content>
        </PortalRoot>
      </TooltipPrimitive.Portal>
    );
  },
);

export interface TooltipProps extends Omit<ComponentPropsWithoutRef<typeof TooltipPrimitive.Root>, "children"> {
  /** 提示内容；为空时直接渲染 children，不挂提示。 */
  content: ReactNode;
  /** 单个可聚焦元素（需转发 ref）。 */
  children: ReactElement;
  side?: TooltipContentProps["side"];
  align?: TooltipContentProps["align"];
  size?: TooltipContentProps["size"];
  delayDuration?: number;
  disabled?: boolean;
  contentClassName?: string;
}

/** 悬停/聚焦提示。只放补充说明，不放必须信息。 */
export function Tooltip({
  content,
  children,
  side = "top",
  align = "center",
  size,
  delayDuration = 400,
  disabled,
  contentClassName,
  ...root
}: TooltipProps) {
  if (disabled || content === null || content === undefined || content === "" || content === false) return children;
  return (
    <TooltipPrimitive.Provider delayDuration={delayDuration} skipDelayDuration={200}>
      <TooltipPrimitive.Root {...root}>
        <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
        <TooltipContent side={side} align={align} size={size} className={contentClassName}>
          {content}
        </TooltipContent>
      </TooltipPrimitive.Root>
    </TooltipPrimitive.Provider>
  );
}
