import * as MenuPrimitive from "@radix-ui/react-dropdown-menu";
import { Check, ChevronRight } from "lucide-react";
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactElement, type ReactNode } from "react";
import { cn } from "./cn";
import { Kbd } from "./Badge";
import { floatingSurface } from "./Popover";
import { OverlayCloseProvider, useControllableOpen, useOverlayBridge } from "./overlayBridge";
import { PortalRoot } from "./PortalRoot";

/** DropdownMenu Root（受控/非受控皆可）：组合式用法请用它，才能接入旧 Esc 栈。 */
export function DropdownMenuRoot({ open, defaultOpen, onOpenChange, ...rest }: ComponentPropsWithoutRef<typeof MenuPrimitive.Root>) {
  const [isOpen, setOpen] = useControllableOpen(open, defaultOpen, onOpenChange);
  return (
    <OverlayCloseProvider close={() => setOpen(false)}>
      <MenuPrimitive.Root open={isOpen} onOpenChange={setOpen} {...rest} />
    </OverlayCloseProvider>
  );
}

const BridgedMenuContent = forwardRef<ElementRef<typeof MenuPrimitive.Content>, ComponentPropsWithoutRef<typeof MenuPrimitive.Content>>(
  function BridgedMenuContent({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside, ...rest }, ref) {
    const bridge = useOverlayBridge({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside });
    return <MenuPrimitive.Content ref={ref} {...rest} {...bridge} />;
  },
);

export const DropdownMenuTrigger = MenuPrimitive.Trigger;
export const DropdownMenuGroup = MenuPrimitive.Group;
export const DropdownMenuSub = MenuPrimitive.Sub;
export const DropdownMenuRadioGroup = MenuPrimitive.RadioGroup;

const ITEM =
  "relative flex h-8 cursor-pointer select-none items-center gap-2 rounded-xs px-2 text-body-compact text-fg outline-none " +
  "data-[highlighted]:bg-raised data-[disabled]:cursor-not-allowed data-[disabled]:text-fg-disabled [&_svg]:size-4 [&_svg]:shrink-0";

export const DropdownMenuContent = forwardRef<ElementRef<typeof MenuPrimitive.Content>, ComponentPropsWithoutRef<typeof MenuPrimitive.Content>>(
  function DropdownMenuContent({ className, sideOffset = 4, collisionPadding = 8, align = "end", ...rest }, ref) {
    return (
      <MenuPrimitive.Portal>
        <PortalRoot>
          <BridgedMenuContent
            ref={ref}
            sideOffset={sideOffset}
            collisionPadding={collisionPadding}
            align={align}
            className={cn(floatingSurface, "avu-scroll max-h-(--radix-dropdown-menu-content-available-height) min-w-44 overflow-y-auto p-1", className)}
            {...rest}
          />
        </PortalRoot>
      </MenuPrimitive.Portal>
    );
  },
);

export interface DropdownMenuItemProps extends ComponentPropsWithoutRef<typeof MenuPrimitive.Item> {
  icon?: ReactNode;
  /** 右侧快捷键提示。 */
  shortcut?: string;
  tone?: "default" | "danger";
}

export const DropdownMenuItem = forwardRef<ElementRef<typeof MenuPrimitive.Item>, DropdownMenuItemProps>(function DropdownMenuItem(
  { className, icon, shortcut, tone = "default", children, ...rest },
  ref,
) {
  return (
    <MenuPrimitive.Item
      ref={ref}
      className={cn(ITEM, tone === "danger" ? "text-danger data-[highlighted]:bg-danger-subtle" : "", className)}
      {...rest}
    >
      {icon ? <span className={cn("flex", tone === "danger" ? "text-danger" : "text-fg-tertiary")}>{icon}</span> : null}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {shortcut ? <Kbd size="sm" className="ml-auto">{shortcut}</Kbd> : null}
    </MenuPrimitive.Item>
  );
});

export const DropdownMenuCheckboxItem = forwardRef<
  ElementRef<typeof MenuPrimitive.CheckboxItem>,
  ComponentPropsWithoutRef<typeof MenuPrimitive.CheckboxItem>
>(function DropdownMenuCheckboxItem({ className, children, ...rest }, ref) {
  return (
    <MenuPrimitive.CheckboxItem ref={ref} className={cn(ITEM, "pl-8", className)} {...rest}>
      <span className="absolute left-2 flex size-4 items-center justify-center text-accent-text">
        <MenuPrimitive.ItemIndicator><Check aria-hidden /></MenuPrimitive.ItemIndicator>
      </span>
      {children}
    </MenuPrimitive.CheckboxItem>
  );
});

export const DropdownMenuRadioItem = forwardRef<
  ElementRef<typeof MenuPrimitive.RadioItem>,
  ComponentPropsWithoutRef<typeof MenuPrimitive.RadioItem>
>(function DropdownMenuRadioItem({ className, children, ...rest }, ref) {
  return (
    <MenuPrimitive.RadioItem ref={ref} className={cn(ITEM, "pl-8", className)} {...rest}>
      <span className="absolute left-2 flex size-4 items-center justify-center text-accent-text">
        <MenuPrimitive.ItemIndicator><Check aria-hidden /></MenuPrimitive.ItemIndicator>
      </span>
      {children}
    </MenuPrimitive.RadioItem>
  );
});

export const DropdownMenuLabel = forwardRef<ElementRef<typeof MenuPrimitive.Label>, ComponentPropsWithoutRef<typeof MenuPrimitive.Label>>(
  function DropdownMenuLabel({ className, ...rest }, ref) {
    return <MenuPrimitive.Label ref={ref} className={cn("px-2 pt-1.5 pb-1 text-micro uppercase text-fg-tertiary", className)} {...rest} />;
  },
);

export const DropdownMenuSeparator = forwardRef<ElementRef<typeof MenuPrimitive.Separator>, ComponentPropsWithoutRef<typeof MenuPrimitive.Separator>>(
  function DropdownMenuSeparator({ className, ...rest }, ref) {
    return <MenuPrimitive.Separator ref={ref} className={cn("-mx-1 my-1 h-px bg-line-subtle", className)} {...rest} />;
  },
);

export const DropdownMenuSubTrigger = forwardRef<
  ElementRef<typeof MenuPrimitive.SubTrigger>,
  ComponentPropsWithoutRef<typeof MenuPrimitive.SubTrigger> & { icon?: ReactNode }
>(function DropdownMenuSubTrigger({ className, icon, children, ...rest }, ref) {
  return (
    <MenuPrimitive.SubTrigger ref={ref} className={cn(ITEM, "data-[state=open]:bg-raised", className)} {...rest}>
      {icon ? <span className="flex text-fg-tertiary">{icon}</span> : null}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      <ChevronRight aria-hidden className="ml-auto text-fg-tertiary" />
    </MenuPrimitive.SubTrigger>
  );
});

export const DropdownMenuSubContent = forwardRef<
  ElementRef<typeof MenuPrimitive.SubContent>,
  ComponentPropsWithoutRef<typeof MenuPrimitive.SubContent>
>(function DropdownMenuSubContent({ className, sideOffset = 4, ...rest }, ref) {
  return (
    <MenuPrimitive.Portal>
      <PortalRoot>
        <MenuPrimitive.SubContent ref={ref} sideOffset={sideOffset} className={cn(floatingSurface, "min-w-40 p-1", className)} {...rest} />
      </PortalRoot>
    </MenuPrimitive.Portal>
  );
});

export interface DropdownMenuAction {
  key: string;
  label: ReactNode;
  icon?: ReactNode;
  shortcut?: string;
  tone?: "default" | "danger";
  disabled?: boolean;
  onSelect: () => void;
}

export interface DropdownMenuProps extends Omit<ComponentPropsWithoutRef<typeof MenuPrimitive.Root>, "children"> {
  /** 触发元素（需转发 ref，通常是 IconButton / Button）。 */
  trigger: ReactElement;
  /** 快捷写法：动作列表，"separator" 为分隔线。与 children 二选一。 */
  items?: (DropdownMenuAction | "separator")[];
  children?: ReactNode;
  align?: "start" | "center" | "end";
  side?: "top" | "right" | "bottom" | "left";
  contentClassName?: string;
}

/** 操作菜单。 */
export function DropdownMenu({ trigger, items, children, align, side, contentClassName, modal = false, ...root }: DropdownMenuProps) {
  return (
    <DropdownMenuRoot modal={modal} {...root}>
      <MenuPrimitive.Trigger asChild>{trigger}</MenuPrimitive.Trigger>
      <DropdownMenuContent align={align} side={side} className={contentClassName}>
        {items
          ? items.map((it, i) =>
              it === "separator" ? (
                <DropdownMenuSeparator key={`sep-${i}`} />
              ) : (
                <DropdownMenuItem key={it.key} icon={it.icon} shortcut={it.shortcut} tone={it.tone} disabled={it.disabled} onSelect={it.onSelect}>
                  {it.label}
                </DropdownMenuItem>
              ),
            )
          : children}
      </DropdownMenuContent>
    </DropdownMenuRoot>
  );
}
