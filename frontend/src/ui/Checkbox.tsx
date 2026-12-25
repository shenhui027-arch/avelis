import * as CheckboxPrimitive from "@radix-ui/react-checkbox";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { Check, Minus } from "lucide-react";
import { forwardRef, useId, type ComponentPropsWithoutRef, type ElementRef, type ReactNode } from "react";
import { cn, focusRing } from "./cn";
import { useFieldControl } from "./Field";

function ChoiceLabel({ id, label, description, disabled, size }: {
  id: string;
  label?: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  size: "sm" | "md";
}) {
  if (!label && !description) return null;
  return (
    <span className="flex min-w-0 flex-col">
      {label ? (
        <label htmlFor={id} className={cn("cursor-pointer", size === "sm" ? "text-body-compact" : "text-body", disabled ? "cursor-not-allowed text-fg-disabled" : "text-fg")}>
          {label}
        </label>
      ) : null}
      {description ? <span id={`${id}-desc`} className="text-caption text-fg-tertiary">{description}</span> : null}
    </span>
  );
}

export interface CheckboxProps extends Omit<ComponentPropsWithoutRef<typeof CheckboxPrimitive.Root>, "children"> {
  size?: "sm" | "md";
  label?: ReactNode;
  description?: ReactNode;
  /** 半选（覆盖 checked 的视觉与 aria-checked=mixed）。 */
  indeterminate?: boolean;
  invalid?: boolean;
  wrapperClassName?: string;
}

/** 复选框；带 label 时整体可点。checked 可传 "indeterminate"。 */
export const Checkbox = forwardRef<ElementRef<typeof CheckboxPrimitive.Root>, CheckboxProps>(function Checkbox(
  { size = "md", label, description, indeterminate, invalid, checked, className, wrapperClassName, id, ...props },
  ref,
) {
  const auto = useId();
  const wired = useFieldControl({ ...props, id, "aria-invalid": invalid || undefined });
  const cid = wired.id ?? `avu-c${auto}`;
  const box = (
    <CheckboxPrimitive.Root
      ref={ref}
      checked={indeterminate ? "indeterminate" : checked}
      {...wired}
      id={cid}
      aria-describedby={[wired["aria-describedby"], description ? `${cid}-desc` : undefined].filter(Boolean).join(" ") || undefined}
      className={cn(
        "avu-reset peer inline-flex shrink-0 cursor-pointer items-center justify-center rounded-xs border border-line-input bg-field text-on-accent transition-colors motion-reduce:transition-none",
        !label && !description && "avu-hit-expand",
        size === "sm" ? "size-3.5 [&_svg]:size-3" : "size-4 [&_svg]:size-3.5",
        "hover:border-line-strong data-[state=checked]:border-accent-solid data-[state=checked]:bg-accent-solid",
        "data-[state=indeterminate]:border-accent-solid data-[state=indeterminate]:bg-accent-solid",
        "aria-invalid:border-danger disabled:cursor-not-allowed disabled:opacity-50",
        focusRing,
        className,
      )}
    >
      <CheckboxPrimitive.Indicator className="flex items-center justify-center">
        {indeterminate || checked === "indeterminate" ? <Minus aria-hidden strokeWidth={3} /> : <Check aria-hidden strokeWidth={3} />}
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  );
  if (!label && !description) return box;
  return (
    <span className={cn("inline-flex items-start gap-2", wrapperClassName)}>
      <span className={cn("flex items-center", size === "sm" ? "h-5" : "h-[22px]")}>{box}</span>
      <ChoiceLabel id={cid} label={label} description={description} disabled={wired.disabled} size={size} />
    </span>
  );
});

export interface SwitchProps extends Omit<ComponentPropsWithoutRef<typeof SwitchPrimitive.Root>, "children"> {
  size?: "sm" | "md";
  label?: ReactNode;
  description?: ReactNode;
  /** label 放在开关左侧（设置行常用）。 */
  labelPosition?: "start" | "end";
  wrapperClassName?: string;
}

/** 开关：立即生效的布尔设置。需要提交的表单项用 Checkbox。 */
export const Switch = forwardRef<ElementRef<typeof SwitchPrimitive.Root>, SwitchProps>(function Switch(
  { size = "md", label, description, labelPosition = "end", className, wrapperClassName, id, ...props },
  ref,
) {
  const auto = useId();
  const wired = useFieldControl({ ...props, id });
  const sid = wired.id ?? `avu-s${auto}`;
  const control = (
    <SwitchPrimitive.Root
      ref={ref}
      {...wired}
      id={sid}
      aria-describedby={[wired["aria-describedby"], description ? `${sid}-desc` : undefined].filter(Boolean).join(" ") || undefined}
      className={cn(
        "avu-reset group relative inline-flex shrink-0 cursor-pointer items-center rounded-full border border-transparent bg-line-strong p-px transition-colors duration-150",
        size === "sm" ? "h-4 w-7" : "h-5 w-9",
        "data-[state=checked]:bg-accent-solid hover:data-[state=checked]:bg-accent-solid-hover disabled:cursor-not-allowed disabled:opacity-50",
        focusRing,
        className,
      )}
    >
      <SwitchPrimitive.Thumb
        className={cn(
          "pointer-events-none block rounded-full bg-on-accent shadow-card transition-transform duration-150",
          size === "sm" ? "size-3 data-[state=checked]:translate-x-3" : "size-4 data-[state=checked]:translate-x-4",
        )}
      />
    </SwitchPrimitive.Root>
  );
  if (!label && !description) return control;
  const text = <ChoiceLabel id={sid} label={label} description={description} disabled={wired.disabled} size={size} />;
  return (
    <span className={cn("inline-flex items-start gap-2.5", labelPosition === "start" && "w-full justify-between", wrapperClassName)}>
      {labelPosition === "start" ? text : null}
      <span className={cn("flex items-center", size === "sm" ? "h-5" : "h-[22px]")}>{control}</span>
      {labelPosition === "end" ? text : null}
    </span>
  );
});
