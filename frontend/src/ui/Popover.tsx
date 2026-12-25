import * as HoverCardPrimitive from "@radix-ui/react-hover-card";
import * as PopoverPrimitive from "@radix-ui/react-popover";
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactElement, type ReactNode } from "react";
import { cn } from "./cn";
import { OverlayCloseProvider, useControllableOpen, useOverlayBridge } from "./overlayBridge";
import { PortalRoot } from "./PortalRoot";

/** 浮层外观（Popover / HoverCard / DropdownMenu 共用）。 */
export const floatingSurface = "avu-pop z-50 rounded-md border border-line-subtle bg-overlay text-fg shadow-float outline-none";

const PAD = { none: "", sm: "p-2", md: "p-3", lg: "p-4" } as const;

/* ----------------------------------- Popover ----------------------------------- */

/** Popover Root（受控/非受控皆可）：组合式用法请用它，才能接入旧 Esc 栈。 */
export function PopoverRoot({ open, defaultOpen, onOpenChange, ...rest }: ComponentPropsWithoutRef<typeof PopoverPrimitive.Root>) {
  const [isOpen, setOpen] = useControllableOpen(open, defaultOpen, onOpenChange);
  return (
    <OverlayCloseProvider close={() => setOpen(false)}>
      <PopoverPrimitive.Root open={isOpen} onOpenChange={setOpen} {...rest} />
    </OverlayCloseProvider>
  );
}

const BridgedPopoverContent = forwardRef<ElementRef<typeof PopoverPrimitive.Content>, ComponentPropsWithoutRef<typeof PopoverPrimitive.Content>>(
  function BridgedPopoverContent({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside, ...rest }, ref) {
    const bridge = useOverlayBridge({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside });
    return <PopoverPrimitive.Content ref={ref} {...rest} {...bridge} />;
  },
);

export const PopoverTrigger = PopoverPrimitive.Trigger;
export const PopoverAnchor = PopoverPrimitive.Anchor;
export const PopoverClose = PopoverPrimitive.Close;

export interface PopoverContentProps extends ComponentPropsWithoutRef<typeof PopoverPrimitive.Content> {
  padding?: keyof typeof PAD;
}

export const PopoverContent = forwardRef<ElementRef<typeof PopoverPrimitive.Content>, PopoverContentProps>(function PopoverContent(
  { className, padding = "md", sideOffset = 6, collisionPadding = 8, align = "start", ...rest },
  ref,
) {
  return (
    <PopoverPrimitive.Portal>
      <PortalRoot>
        <BridgedPopoverContent
          ref={ref}
          sideOffset={sideOffset}
          collisionPadding={collisionPadding}
          align={align}
          className={cn(floatingSurface, "max-h-(--radix-popover-content-available-height) overflow-auto avu-scroll", PAD[padding], className)}
          {...rest}
        />
      </PortalRoot>
    </PopoverPrimitive.Portal>
  );
});

export interface PopoverProps extends Omit<ComponentPropsWithoutRef<typeof PopoverPrimitive.Root>, "children"> {
  /** 触发元素（需转发 ref，通常是 Button）。 */
  trigger: ReactElement;
  children: ReactNode;
  side?: PopoverContentProps["side"];
  align?: PopoverContentProps["align"];
  padding?: PopoverContentProps["padding"];
  /** 内容宽度类名，例如 "w-72"。 */
  contentClassName?: string;
  /** 读屏名称（内容没有标题时）。 */
  "aria-label"?: string;
}

/** 点击弹出的浮层：筛选器、小表单、说明卡片。 */
export function Popover({ trigger, children, side, align, padding, contentClassName, "aria-label": ariaLabel, ...root }: PopoverProps) {
  return (
    <PopoverRoot {...root}>
      <PopoverPrimitive.Trigger asChild>{trigger}</PopoverPrimitive.Trigger>
      <PopoverContent side={side} align={align} padding={padding} className={contentClassName} aria-label={ariaLabel}>
        {children}
      </PopoverContent>
    </PopoverRoot>
  );
}

/* ---------------------------------- HoverCard ---------------------------------- */

export const HoverCardRoot = HoverCardPrimitive.Root;
export const HoverCardTrigger = HoverCardPrimitive.Trigger;

export interface HoverCardContentProps extends ComponentPropsWithoutRef<typeof HoverCardPrimitive.Content> {
  padding?: keyof typeof PAD;
}

export const HoverCardContent = forwardRef<ElementRef<typeof HoverCardPrimitive.Content>, HoverCardContentProps>(
  function HoverCardContent({ className, padding = "md", sideOffset = 6, collisionPadding = 8, ...rest }, ref) {
    return (
      <HoverCardPrimitive.Portal>
        <PortalRoot>
          <HoverCardPrimitive.Content
            ref={ref}
            sideOffset={sideOffset}
            collisionPadding={collisionPadding}
            className={cn(floatingSurface, "w-72", PAD[padding], className)}
            {...rest}
          />
        </PortalRoot>
      </HoverCardPrimitive.Portal>
    );
  },
);

export interface HoverCardProps extends Omit<ComponentPropsWithoutRef<typeof HoverCardPrimitive.Root>, "children"> {
  trigger: ReactElement;
  children: ReactNode;
  side?: HoverCardContentProps["side"];
  align?: HoverCardContentProps["align"];
  padding?: HoverCardContentProps["padding"];
  contentClassName?: string;
}

/** 悬停预览卡（实体摘要、溯源信息）。内容不可只靠悬停获得：触发元素本身应可点进详情。 */
export function HoverCard({ trigger, children, side = "bottom", align = "start", padding, contentClassName, openDelay = 300, closeDelay = 120, ...root }: HoverCardProps) {
  return (
    <HoverCardPrimitive.Root openDelay={openDelay} closeDelay={closeDelay} {...root}>
      <HoverCardPrimitive.Trigger asChild>{trigger}</HoverCardPrimitive.Trigger>
      <HoverCardContent side={side} align={align} padding={padding} className={contentClassName}>
        {children}
      </HoverCardContent>
    </HoverCardPrimitive.Root>
  );
}
