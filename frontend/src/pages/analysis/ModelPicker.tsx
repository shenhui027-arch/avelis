// 输入框底栏的模型与思考强度选择器（参照 Claude Code：只写模型名与档位，点开同一菜单切换；选择记在本机，下次默认沿用）。
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "../../api/client";
import { Icon } from "../../components/Icon";
import { usePopover } from "../../components/overlay";
import { t } from "../../i18n";

type Effort = { value: string; label: string };
export type AnalysisModel = { provider_id: string; provider_name: string; model_id: string; efforts: Effort[];
  context_window: number | null; context_window_source?: string | null };
export type ModelChoice = { provider_id: string; model_id: string; reasoning_effort: string | null };
type ModelList = { models: AnalysisModel[]; default: ModelChoice | null };

const KEY = "avelis.analysis.model";

export const useAnalysisModels = () => useQuery({ queryKey: ["analysis-models"], staleTime: 60_000,
  queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/models", { signal })) as Promise<ModelList> });

function readSaved(): ModelChoice | null {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "null");
  } catch {
    return null;
  }
}

/** 当前选择：传入的（续问沿用上一次）或本机记住的优先，失效时回到默认；body 是请求体里要带的字段。 */
export function useModelChoice(initial?: ModelChoice | null) {
  const list = useAnalysisModels();
  const [saved, setSaved] = useState<ModelChoice | null>(() => initial ?? readSaved());
  const models = list.data?.models ?? [];
  const find = (c: ModelChoice | null) => c && models.find((m) => m.provider_id === c.provider_id && m.model_id === c.model_id);
  const model = find(saved) ?? find(list.data?.default ?? null) ?? models[0];
  const preferred = find(saved) ? saved?.reasoning_effort : list.data?.default?.reasoning_effort;
  const fallback = list.data?.default?.reasoning_effort;
  const effort = model?.efforts.some((e) => e.value === preferred) ? preferred ?? null
    : model?.efforts.some((e) => e.value === fallback) ? fallback ?? null : null;
  const choice: ModelChoice | null = model ? { provider_id: model.provider_id, model_id: model.model_id, reasoning_effort: effort } : null;
  const set = (next: ModelChoice) => {
    setSaved(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      // 拿不到存储时只在本次生效
    }
  };
  return { models, model, choice, set,
    body: choice ? { model: { provider_id: choice.provider_id, model_id: choice.model_id }, reasoning_effort: choice.reasoning_effort } : {} };
}

/** 模型名与思考档位：一个轻量文字按钮，打开模型与档位菜单。没有可选模型时不显示。 */
export function ModelPicker({ state }: { state: ReturnType<typeof useModelChoice> }) {
  const { models, model, choice, set } = state;
  const { open, setOpen, ref, triggerRef, menuRef, onTriggerKeyDown, onMenuKeyDown } = usePopover({ focusChecked: true });
  if (!model || !choice) return null;
  const effortLabel = model.efforts.find((e) => e.value === choice.reasoning_effort)?.label;
  const pick = (m: AnalysisModel) => set({ provider_id: m.provider_id, model_id: m.model_id,
    reasoning_effort: m.efforts.some((x) => x.value === choice.reasoning_effort) ? choice.reasoning_effort : null });
  return (
    <div className="av-mbar" ref={ref}>
      <button
        ref={triggerRef}
        type="button"
        className="av-mbar__btn av-chip__btn rounded-full border border-line-subtle px-2.5 text-caption-strong transition-colors hover:border-line-strong hover:bg-raised hover:text-fg aria-expanded:border-line-strong aria-expanded:bg-raised aria-expanded:text-fg"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        onKeyDown={onTriggerKeyDown}
        title={t("切换模型与思考强度")}
      >
        <span className="av-mbar__model text-fg">{model.model_id}</span>
        {effortLabel ? <span className="av-mbar__effort">{effortLabel}</span> : null}
        <Icon name="chevronDown" small className="text-fg-tertiary" />
      </button>
      {open ? (
        <div ref={menuRef} className="av-menu av-menu--up av-mbar__menu" role="menu" tabIndex={-1} onKeyDown={onMenuKeyDown}>
          <div className="av-mbar__sec">{t("模型")}</div>
          {models.map((m) => {
            const current = m.provider_id === choice.provider_id && m.model_id === choice.model_id;
            return (
              <button key={`${m.provider_id}/${m.model_id}`} type="button" role="menuitemradio" aria-checked={current}
                className="av-menu__item av-mbar__item" onClick={() => pick(m)}>
                <span className="av-mbar__check">{current ? <Icon name="check" /> : null}</span>
                <span>{m.model_id}</span>
                {models.filter((x) => x.model_id === m.model_id).length > 1 ? <span className="av-mbar__meta">{m.provider_name}</span> : <span />}
              </button>
            );
          })}
          {model.efforts.length ? <>
            <div className="av-mbar__sec">{t("思考强度")}</div>
            <div className="av-mbar__efforts" role="radiogroup" aria-label={t("思考强度")}>
              {model.efforts.map((e) => (
                <button key={e.value} type="button" role="radio" aria-checked={e.value === choice.reasoning_effort}
                  onClick={() => set({ ...choice, reasoning_effort: e.value })}>{e.label}</button>
              ))}
            </div>
          </> : null}
        </div>
      ) : null}
    </div>
  );
}
