import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { forwardRef, useState, type ComponentPropsWithoutRef, type ElementRef, type ReactElement, type ReactNode } from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { cn, focusRing } from "./cn";
import { OverlayCloseProvider, useControllableOpen, useOverlayBridge } from "./overlayBridge";
import { PortalRoot } from "./PortalRoot";

/** Dialog Root（受控/非受控皆可）：组合式用法请用它而不是 Radix 原始 Root，才能接入旧 Esc 栈。 */
export function DialogRoot({ open, defaultOpen, onOpenChange, ...rest }: ComponentPropsWithoutRef<typeof DialogPrimitive.Root>) {
  const [isOpen, setOpen] = useControllableOpen(open, defaultOpen, onOpenChange);
  return (
    <OverlayCloseProvider close={() => setOpen(false)}>
      <DialogPrimitive.Root open={isOpen} onOpenChange={setOpen} {...rest} />
    </OverlayCloseProvider>
  );
}

/** 只在打开时挂载（位于 Portal 内），负责桥接旧浮层栈。 */
const BridgedContent = forwardRef<ElementRef<typeof DialogPrimitive.Content>, ComponentPropsWithoutRef<typeof DialogPrimitive.Content>>(
  function BridgedContent({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside, ...rest }, ref) {
    const bridge = useOverlayBridge({ onEscapeKeyDown, onInteractOutside, onPointerDownOutside });
    return <DialogPrimitive.Content ref={ref} {...rest} {...bridge} />;
  },
);

export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;

const DIALOG_WIDTH = { sm: "w-[400px]", md: "w-[520px]", lg: "w-[720px]", xl: "w-[960px]" } as const;
export type DialogSize = keyof typeof DIALOG_WIDTH;

/** 没有描述时显式声明 aria-describedby=undefined（消除 Radix 警告）；有描述时不传，让 Radix 自动接线。 */
function noDescription(description: ReactNode): { "aria-describedby"?: undefined } {
  return description ? {} : { "aria-describedby": undefined };
}

function CloseButton({ className }: { className?: string }) {
  return (
    <DialogPrimitive.Close
      aria-label={t("关闭")}
      className={cn(
        "avu-reset flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary transition-colors hover:bg-raised hover:text-fg",
        focusRing,
        className,
      )}
    >
      <X aria-hidden className="size-4" />
    </DialogPrimitive.Close>
  );
}

const Scrim = forwardRef<ElementRef<typeof DialogPrimitive.Overlay>, ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>>(
  function Scrim({ className, ...rest }, ref) {
    return <DialogPrimitive.Overlay ref={ref} className={cn("avu-scrim fixed inset-0 z-50 bg-scrim", className)} {...rest} />;
  },
);

export interface DialogContentProps extends ComponentPropsWithoutRef<typeof DialogPrimitive.Content> {
  size?: DialogSize;
  hideClose?: boolean;
}

export const DialogContent = forwardRef<ElementRef<typeof DialogPrimitive.Content>, DialogContentProps>(function DialogContent(
  { size = "md", hideClose, className, children, ...rest },
  ref,
) {
  return (
    <DialogPrimitive.Portal>
      <PortalRoot>
        <Scrim />
        <BridgedContent
          ref={ref}
          className={cn(
            "avu-dialog fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100vh-64px)] max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 flex-col",
            "rounded-xl border border-line-subtle bg-overlay text-fg shadow-modal outline-none",
            DIALOG_WIDTH[size],
            className,
          )}
          {...rest}
        >
          {children}
          {hideClose ? null : <CloseButton className="absolute top-3.5 right-3.5" />}
        </BridgedContent>
      </PortalRoot>
    </DialogPrimitive.Portal>
  );
});

export function DialogHeader({ title, description, className, children }: {
  title: ReactNode;
  description?: ReactNode;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div className={cn("flex flex-col gap-1 px-5 pt-5 pr-12 pb-3", className)}>
      <DialogPrimitive.Title className="m-0 text-title-md text-fg">{title}</DialogPrimitive.Title>
      {description ? (
        <DialogPrimitive.Description className="m-0 text-body-compact text-fg-secondary">{description}</DialogPrimitive.Description>
      ) : null}
      {children}
    </div>
  );
}

export function DialogBody({ className, children }: { className?: string; children?: ReactNode }) {
  return <div className={cn("avu-scroll min-h-0 flex-1 overflow-y-auto px-5 py-2 text-body text-fg", className)}>{children}</div>;
}

export function DialogFooter({ className, children, start }: { className?: string; children?: ReactNode; /** 左侧附加内容。 */ start?: ReactNode }) {
  return (
    <div className={cn("flex items-center justify-end gap-2 px-5 pt-3 pb-5", start ? "justify-between" : null, className)}>
      {start ? <div className="flex min-w-0 items-center gap-2 text-caption text-fg-tertiary">{start}</div> : null}
      <div className="flex items-center gap-2">{children}</div>
    </div>
  );
}

export interface DialogProps {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** 可选触发元素（需转发 ref）。 */
  trigger?: ReactElement;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  /** 底部按钮区。 */
  footer?: ReactNode;
  size?: DialogSize;
  hideClose?: boolean;
  /** 阻止点外部关闭（有未保存输入时）。 */
  dismissible?: boolean;
  className?: string;
  bodyClassName?: string;
}

/** 模态对话框：rounded-xl + shadow-modal，标题必填（读屏名称）。 */
export function Dialog({
  open, defaultOpen, onOpenChange, trigger, title, description, children, footer, size, hideClose, dismissible = true, className, bodyClassName,
}: DialogProps) {
  return (
    <DialogRoot open={open} defaultOpen={defaultOpen} onOpenChange={onOpenChange}>
      {trigger ? <DialogPrimitive.Trigger asChild>{trigger}</DialogPrimitive.Trigger> : null}
      <DialogContent
        size={size}
        hideClose={hideClose}
        className={className}
        {...noDescription(description)}
        onPointerDownOutside={dismissible ? undefined : (e) => e.preventDefault()}
        onInteractOutside={dismissible ? undefined : (e) => e.preventDefault()}
      >
        <DialogHeader title={title} description={description} />
        {children ? <DialogBody className={bodyClassName}>{children}</DialogBody> : null}
        {footer ? <DialogFooter>{footer}</DialogFooter> : <div className="h-3" />}
      </DialogContent>
    </DialogRoot>
  );
}

export interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  /** 额外内容（影响范围列表、输入确认等）。 */
  children?: ReactNode;
  /** 默认「确认」。 */
  confirmLabel?: ReactNode;
  /** 默认「取消」。 */
  cancelLabel?: ReactNode;
  /** danger：确认按钮为红色（删除、不可逆操作）。 */
  tone?: "default" | "danger";
  /** 可返回 Promise：等待期间按钮 loading，完成后自动关闭；抛错时保持打开。 */
  onConfirm: () => void | Promise<unknown>;
  onCancel?: () => void;
  confirmDisabled?: boolean;
  /** 外部控制的 loading（覆盖内部 Promise 状态）。 */
  loading?: boolean;
}

/** 二次确认对话框（替代浏览器原生确认框）。 */
export function ConfirmDialog({
  open, onOpenChange, title, description, children, confirmLabel, cancelLabel, tone = "default",
  onConfirm, onCancel, confirmDisabled, loading,
}: ConfirmDialogProps) {
  const [pending, setPending] = useState(false);
  const busy = loading ?? pending;
  const run = async () => {
    try {
      const result = onConfirm();
      if (result && typeof (result as Promise<unknown>).then === "function") {
        setPending(true);
        await result;
      }
      onOpenChange(false);
    } catch {
      // 调用方负责提示错误；对话框保持打开以便重试
    } finally {
      setPending(false);
    }
  };
  return (
    <DialogRoot
      open={open}
      onOpenChange={(next) => {
        if (busy) return;
        if (!next) onCancel?.();
        onOpenChange(next);
      }}
    >
      <DialogContent size="sm" hideClose role="alertdialog" {...noDescription(description)}>
        <DialogHeader title={title} description={description} className="pr-5" />
        {children ? <DialogBody>{children}</DialogBody> : null}
        <DialogFooter>
          <DialogPrimitive.Close asChild>
            <Button variant="secondary" disabled={busy}>{cancelLabel ?? t("取消")}</Button>
          </DialogPrimitive.Close>
          <Button
            variant={tone === "danger" ? "danger" : "primary"}
            loading={busy}
            disabled={confirmDisabled}
            onClick={() => void run()}
          >
            {confirmLabel ?? t("确认")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}

const DRAWER_WIDTH = { md: "w-(--size-drawer-md)", lg: "w-(--size-drawer-lg)" } as const;

export interface DrawerProps {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  trigger?: ReactElement;
  title: ReactNode;
  description?: ReactNode;
  /** 标题右侧操作（关闭按钮左边）。 */
  actions?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  /** md = 480px，lg = 640px（令牌 --size-drawer-md/lg）。 */
  size?: keyof typeof DRAWER_WIDTH;
  /** 不加遮罩、不锁页面（边看列表边看详情）。 */
  modal?: boolean;
  className?: string;
  bodyClassName?: string;
}

/** 右侧抽屉：详情、编辑表单。 */
export function Drawer({
  open, defaultOpen, onOpenChange, trigger, title, description, actions, children, footer, size = "md", modal = true, className, bodyClassName,
}: DrawerProps) {
  return (
    <DialogRoot open={open} defaultOpen={defaultOpen} onOpenChange={onOpenChange} modal={modal}>
      {trigger ? <DialogPrimitive.Trigger asChild>{trigger}</DialogPrimitive.Trigger> : null}
      <DialogPrimitive.Portal>
        <PortalRoot>
          {modal ? <Scrim /> : null}
          <BridgedContent
            {...noDescription(description)}
            onInteractOutside={modal ? undefined : (e) => e.preventDefault()}
            className={cn(
              "avu-drawer fixed inset-y-0 right-0 z-50 flex max-w-[100vw] flex-col border-l border-line-subtle bg-overlay text-fg shadow-modal outline-none",
              DRAWER_WIDTH[size],
              className,
            )}
          >
            <div className="flex shrink-0 items-start gap-3 border-b border-line-subtle px-5 py-4">
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <DialogPrimitive.Title className="m-0 truncate text-heading text-fg">{title}</DialogPrimitive.Title>
                {description ? (
                  <DialogPrimitive.Description className="m-0 text-caption text-fg-tertiary">{description}</DialogPrimitive.Description>
                ) : null}
              </div>
              {actions ? <div className="flex shrink-0 items-center gap-1">{actions}</div> : null}
              <CloseButton className="-mr-1.5" />
            </div>
            <div className={cn("avu-scroll min-h-0 flex-1 overflow-y-auto px-5 py-4", bodyClassName)}>{children}</div>
            {footer ? (
              <div className="flex shrink-0 items-center justify-end gap-2 border-t border-line-subtle px-5 py-3">{footer}</div>
            ) : null}
          </BridgedContent>
        </PortalRoot>
      </DialogPrimitive.Portal>
    </DialogRoot>
  );
}
