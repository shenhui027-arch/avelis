import {
  createContext,
  forwardRef,
  useContext,
  useId,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from "react";
import { t } from "../i18n";
import { cn } from "./cn";

interface FieldContextValue {
  id: string;
  hintId?: string;
  errorId?: string;
  invalid: boolean;
  required?: boolean;
  disabled?: boolean;
}

const FieldContext = createContext<FieldContextValue | null>(null);

/** 表单控件读取 Field 的 id / aria 接线；不在 Field 里时原样返回。 */
export function useFieldControl<P extends {
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false" | "grammar" | "spelling";
  "aria-required"?: boolean | "true" | "false";
  disabled?: boolean;
}>(props: P): P {
  const field = useContext(FieldContext);
  if (!field) return props;
  const describedBy = [props["aria-describedby"], field.errorId, field.hintId].filter(Boolean).join(" ") || undefined;
  return {
    ...props,
    id: props.id ?? field.id,
    "aria-describedby": describedBy,
    "aria-invalid": props["aria-invalid"] ?? (field.invalid || undefined),
    "aria-required": props["aria-required"] ?? (field.required || undefined),
    disabled: props.disabled ?? field.disabled,
  };
}

export function useFieldContext() {
  return useContext(FieldContext);
}

export interface FieldProps extends Omit<ComponentPropsWithoutRef<"div">, "children"> {
  label?: ReactNode;
  /** 说明文字，挂到 aria-describedby。 */
  hint?: ReactNode;
  /** 错误文字：存在时控件 aria-invalid，并替代 hint 的视觉位置。 */
  error?: ReactNode;
  required?: boolean;
  /** 标签右侧显示「可选」。 */
  optional?: boolean;
  disabled?: boolean;
  /** 控件 id；默认自动生成。 */
  htmlFor?: string;
  /** 标签与控件横排（设置页常用）。 */
  orientation?: "vertical" | "horizontal";
  /** 标签右侧附加内容（如字数、帮助链接）。 */
  labelAside?: ReactNode;
  children: ReactNode;
}

/** 表单字段：标签 + 控件 + 说明/错误，自动接线 id、aria-describedby、aria-invalid。 */
export const Field = forwardRef<HTMLDivElement, FieldProps>(function Field(
  { label, hint, error, required, optional, disabled, htmlFor, orientation = "vertical", labelAside, className, children, ...rest },
  ref,
) {
  const auto = useId();
  const id = htmlFor ?? `avu-f${auto}`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const horizontal = orientation === "horizontal";
  return (
    <FieldContext.Provider value={{ id, hintId, errorId, invalid: !!error, required, disabled }}>
      <div
        ref={ref}
        data-invalid={error ? "" : undefined}
        className={cn(horizontal ? "grid grid-cols-[minmax(0,220px)_minmax(0,1fr)] items-start gap-x-6 gap-y-1" : "flex flex-col gap-1.5", className)}
        {...rest}
      >
        {label || labelAside ? (
          <div className={cn("flex min-w-0 items-baseline justify-between gap-2", horizontal && "pt-1.5")}>
            {label ? (
              <label htmlFor={id} className={cn("text-body-compact-strong text-fg", disabled && "text-fg-disabled")}>
                {label}
                {required ? <span aria-hidden className="ml-0.5 text-danger">*</span> : null}
                {optional && !required ? <span className="ml-1.5 text-caption text-fg-tertiary">{t("可选")}</span> : null}
              </label>
            ) : <span />}
            {labelAside ? <span className="text-caption text-fg-tertiary">{labelAside}</span> : null}
          </div>
        ) : null}
        <div className="flex min-w-0 flex-col gap-1.5">
          {children}
          {error ? (
            <p id={errorId} className="m-0 text-caption text-danger">{error}</p>
          ) : null}
          {hint ? (
            <p id={hintId} className="m-0 text-caption text-fg-tertiary">{hint}</p>
          ) : null}
        </div>
      </div>
    </FieldContext.Provider>
  );
});

export type ControlSize = "sm" | "md" | "lg";

export const CONTROL_HEIGHT: Record<ControlSize, string> = {
  sm: "h-(--size-control-sm) text-body-compact",
  md: "h-(--size-control-md) text-body-compact",
  lg: "h-(--size-control-lg) text-body",
};

/** 输入框外框（Input / Select 触发器 / DateRange 触发器共用）。 */
export const controlFrame =
  "rounded-sm border border-line-input bg-field text-fg transition-colors duration-150 " +
  "hover:border-line-strong focus-within:border-accent focus-visible:border-accent " +
  "aria-invalid:border-danger data-[invalid]:border-danger " +
  "disabled:cursor-not-allowed disabled:opacity-50 data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50";

export interface InputProps extends Omit<ComponentPropsWithoutRef<"input">, "size" | "prefix"> {
  size?: ControlSize;
  /** 内嵌前缀（图标或文字），点击不抢焦点。 */
  prefix?: ReactNode;
  suffix?: ReactNode;
  invalid?: boolean;
  /** 外框 className（className 作用于 input 本身）。 */
  wrapperClassName?: string;
  /** 数字输入：右对齐 + 等宽数字。 */
  numeric?: boolean;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { size = "md", prefix, suffix, invalid, wrapperClassName, numeric, className, type = "text", disabled, ...props },
  ref,
) {
  const wired = useFieldControl({ ...props, disabled, "aria-invalid": invalid || props["aria-invalid"] || undefined });
  return (
    <div
      data-invalid={wired["aria-invalid"] ? "" : undefined}
      data-disabled={wired.disabled ? "" : undefined}
      className={cn(
        controlFrame,
        CONTROL_HEIGHT[size],
        "flex w-full min-w-0 items-center gap-2 px-2.5 focus-within:outline-2 focus-within:outline-offset-0 focus-within:outline-accent-subtle",
        wrapperClassName,
      )}
    >
      {prefix ? <span className="flex shrink-0 items-center text-fg-tertiary [&_svg]:size-4">{prefix}</span> : null}
      <input
        ref={ref}
        type={type}
        className={cn(
          "avu-reset h-full w-full min-w-0 flex-1 bg-transparent outline-none disabled:cursor-not-allowed",
          numeric && "text-right tabular-nums",
          className,
        )}
        {...wired}
      />
      {suffix ? <span className="flex shrink-0 items-center text-fg-tertiary [&_svg]:size-4">{suffix}</span> : null}
    </div>
  );
});

export interface TextareaProps extends ComponentPropsWithoutRef<"textarea"> {
  invalid?: boolean;
  /** 等宽字体（SQL、JSON）。 */
  mono?: boolean;
  resize?: "none" | "vertical" | "both";
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { invalid, mono, resize = "vertical", className, rows = 4, disabled, ...props },
  ref,
) {
  const wired = useFieldControl({ ...props, disabled, "aria-invalid": invalid || props["aria-invalid"] || undefined });
  return (
    <textarea
      ref={ref}
      rows={rows}
      className={cn(
        "avu-reset",
        controlFrame,
        "block w-full min-w-0 px-2.5 py-1.5 outline-none focus:border-accent",
        mono ? "font-code text-mono-strong" : "text-body-compact",
        resize === "none" ? "resize-none" : resize === "both" ? "resize" : "resize-y",
        className,
      )}
      {...wired}
    />
  );
});
