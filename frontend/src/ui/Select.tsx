import * as SelectPrimitive from "@radix-ui/react-select";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ForwardedRef, type ReactNode, type Ref } from "react";
import { t } from "../i18n";
import { cn, focusRing } from "./cn";
import { CONTROL_HEIGHT, controlFrame, useFieldContext, useFieldControl, type ControlSize } from "./Field";
import { useControllableOpen, useOverlayBridge } from "./overlayBridge";

export interface SelectOption<V extends string = string> {
  /** Radix 不允许空字符串作为选项值；「不限」请用 "all" 之类的哨兵值。 */
  value: V;
  label: ReactNode;
  /** 触发器上显示的简短文字（默认同 label）。 */
  short?: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  disabled?: boolean;
}

export interface SelectGroup<V extends string = string> {
  label?: ReactNode;
  options: SelectOption<V>[];
}

export interface SelectProps<V extends string = string> {
  value?: V;
  defaultValue?: V;
  onValueChange?: (value: V) => void;
  /** 扁平选项；与 groups 二选一。 */
  options?: SelectOption<V>[];
  groups?: SelectGroup<V>[];
  placeholder?: ReactNode;
  size?: ControlSize;
  /** ghost：无边框，用于工具栏内联。 */
  variant?: "default" | "ghost";
  /** 是否占满容器宽度；默认在 Field 内为 true，工具栏/独立使用为 false（按内容自适应，避免超长拉伸）。 */
  fullWidth?: boolean;
  invalid?: boolean;
  disabled?: boolean;
  required?: boolean;
  name?: string;
  id?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** 触发器前缀（图标或「排序：」之类的标签）。 */
  prefix?: ReactNode;
  className?: string;
  contentClassName?: string;
  "aria-label"?: string;
  "aria-describedby"?: string;
}

function SelectImpl<V extends string = string>(
  {
    value, defaultValue, onValueChange, options, groups, placeholder, size = "md", variant = "default", fullWidth,
    invalid, disabled, required, name, id, open, onOpenChange, prefix, className, contentClassName, ...aria
  }: SelectProps<V>,
  ref: ForwardedRef<HTMLButtonElement>,
) {
  const inField = useFieldContext() !== null;
  const isFullWidth = fullWidth ?? inField;
  const wired = useFieldControl({ id, disabled, "aria-invalid": invalid || undefined, "aria-describedby": aria["aria-describedby"] });
  const allGroups: SelectGroup<V>[] = groups ?? [{ options: options ?? [] }];
  const hasEmptyOption = allGroups.some((g) => g.options.some((o) => o.value === ""));
  const safeValue = value === "" && !hasEmptyOption ? undefined : value;
  const safeDefaultValue = defaultValue === "" && !hasEmptyOption ? undefined : defaultValue;
  const [isOpen, setOpen] = useControllableOpen(open, undefined, onOpenChange);
  const bridge = useOverlayBridge({}, { active: isOpen, close: () => setOpen(false) });
  return (
    <SelectPrimitive.Root
      value={safeValue}
      defaultValue={safeDefaultValue}
      onValueChange={(v) => onValueChange?.(v as V)}
      disabled={wired.disabled}
      required={required}
      name={name}
      open={isOpen}
      onOpenChange={setOpen}
    >
      <SelectPrimitive.Trigger
        ref={ref}
        id={wired.id}
        aria-label={aria["aria-label"]}
        aria-describedby={wired["aria-describedby"]}
        aria-invalid={wired["aria-invalid"]}
        data-invalid={wired["aria-invalid"] ? "" : undefined}
        className={cn(
          "avu-reset group inline-flex min-w-0 cursor-pointer items-center justify-between gap-2 px-2.5 text-left",
          CONTROL_HEIGHT[size],
          variant === "default"
            ? cn(controlFrame, "outline-none data-[state=open]:border-accent data-[state=open]:shadow-ring")
            : cn("rounded-sm text-fg-secondary transition-colors hover:bg-raised hover:text-fg data-[disabled]:opacity-50", focusRing),
          variant === "default" && (isFullWidth ? "w-full" : "w-auto shrink-0"),
          "data-[placeholder]:text-fg-tertiary",
          className,
        )}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          {prefix ? <span className="flex shrink-0 items-center text-fg-tertiary [&_svg]:size-4">{prefix}</span> : null}
          <span className="truncate">
            <SelectPrimitive.Value placeholder={placeholder ?? t("请选择")} />
          </span>
        </span>
        <SelectPrimitive.Icon asChild>
          <ChevronDown aria-hidden className="size-4 shrink-0 text-fg-tertiary transition-transform duration-150 group-data-[state=open]:rotate-180" />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectContent className={contentClassName} onEscapeKeyDown={bridge.onEscapeKeyDown} onPointerDownOutside={bridge.onPointerDownOutside}>
        {allGroups.map((g, gi) => (
          <SelectPrimitive.Group key={gi}>
            {gi > 0 ? <SelectPrimitive.Separator className="mx-1 my-1 h-px bg-line-subtle" /> : null}
            {g.label ? (
              <SelectPrimitive.Label className="px-2 pt-1.5 pb-1 text-micro uppercase text-fg-tertiary">{g.label}</SelectPrimitive.Label>
            ) : null}
            {g.options.map((o) => (
              <SelectItem key={o.value} value={o.value} disabled={o.disabled} icon={o.icon} description={o.description} short={o.short}>
                {o.label}
              </SelectItem>
            ))}
          </SelectPrimitive.Group>
        ))}
      </SelectContent>
    </SelectPrimitive.Root>
  );
}

/** 下拉选择（Radix Select）。禁止使用原生下拉。 */
export const Select = forwardRef(SelectImpl) as <V extends string = string>(
  props: SelectProps<V> & { ref?: Ref<HTMLButtonElement> },
) => ReturnType<typeof SelectImpl>;

export const SelectContent = forwardRef<ElementRef<typeof SelectPrimitive.Content>, ComponentPropsWithoutRef<typeof SelectPrimitive.Content>>(
  function SelectContent({ className, children, position = "popper", sideOffset = 4, ...rest }, ref) {
    return (
      <SelectPrimitive.Portal>
        {/* Closed selects keep their items mounted in a detached fragment. A persistent
            body wrapper would be hidden by an enclosing dialog before this list opens. */}
        <SelectPrimitive.Content
          ref={ref}
          position={position}
          sideOffset={sideOffset}
          collisionPadding={8}
          className={cn(
            "av-root avu-root avu-pop relative z-50 overflow-hidden rounded-md border border-line-subtle bg-overlay text-fg shadow-float",
            position === "popper" && "max-h-(--radix-select-content-available-height) min-w-(--radix-select-trigger-width)",
            className,
          )}
          {...rest}
        >
          <SelectPrimitive.ScrollUpButton className="flex h-6 cursor-default items-center justify-center text-fg-tertiary">
            <ChevronUp aria-hidden className="size-4" />
          </SelectPrimitive.ScrollUpButton>
          <SelectPrimitive.Viewport className="avu-scroll max-h-80 p-1">{children}</SelectPrimitive.Viewport>
          <SelectPrimitive.ScrollDownButton className="flex h-6 cursor-default items-center justify-center text-fg-tertiary">
            <ChevronDown aria-hidden className="size-4" />
          </SelectPrimitive.ScrollDownButton>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    );
  },
);

export interface SelectItemProps extends ComponentPropsWithoutRef<typeof SelectPrimitive.Item> {
  icon?: ReactNode;
  description?: ReactNode;
  short?: ReactNode;
}

export const SelectItem = forwardRef<ElementRef<typeof SelectPrimitive.Item>, SelectItemProps>(function SelectItem(
  { className, children, icon, description, short, ...rest },
  ref,
) {
  return (
    <SelectPrimitive.Item
      ref={ref}
      className={cn(
        "relative flex cursor-pointer select-none items-start gap-2 rounded-xs py-1.5 pr-8 pl-2 text-body-compact text-fg outline-none",
        "data-[highlighted]:bg-raised data-[state=checked]:text-accent-text data-[disabled]:cursor-not-allowed data-[disabled]:text-fg-disabled",
        className,
      )}
      {...rest}
    >
      {icon ? <span className="mt-0.5 flex shrink-0 items-center text-fg-tertiary [&_svg]:size-4">{icon}</span> : null}
      <span className="flex min-w-0 flex-col">
        {short ? (
          <>
            <span className="hidden"><SelectPrimitive.ItemText>{short}</SelectPrimitive.ItemText></span>
            <span className="truncate">{children}</span>
          </>
        ) : (
          <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
        )}
        {description ? <span className="text-caption text-fg-tertiary">{description}</span> : null}
      </span>
      <SelectPrimitive.ItemIndicator className="absolute top-2 right-2 flex items-center text-accent-text">
        <Check aria-hidden className="size-4" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );
});
