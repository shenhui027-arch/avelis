import { useId } from "react";
import { z } from "zod/v4";

import { Icon } from "../../components/Icon";
import { currentLanguage, t } from "../../i18n";
import "./templatePicker.css";

export type DashboardTemplate = {
  layout: "ranking" | "trend";
  title: string;
  description: string;
  primary: string;
  secondary: string;
  dimension: string;
};

// 必须在创建第一个对象模式前关闭 JIT，避免触发页面 CSP 的动态代码限制。
z.config({ jitless: true });

const templateCopy = z.object({
  title: z.string().trim().min(1),
  description: z.string().trim().min(1),
  primary: z.string().trim().min(1),
  secondary: z.string().trim().min(1),
  dimension: z.string().trim().min(1),
});
const localizedTemplates = z.object({ ranking: templateCopy, trend: templateCopy });
const templateFile = z.object({ "zh-CN": localizedTemplates, "zh-TW": localizedTemplates, en: localizedTemplates });

export async function loadDashboardTemplates(signal?: AbortSignal): Promise<DashboardTemplate[]> {
  const response = await fetch(`${import.meta.env.BASE_URL}dashboard-templates.json`, { signal });
  if (!response.ok) throw new Error(`Dashboard templates HTTP ${response.status}`);
  const { ranking, trend } = templateFile.parse(await response.json())[currentLanguage()];
  return [{ layout: "ranking", ...ranking }, { layout: "trend", ...trend }];
}

function LayoutPreview({ first, withSecondary }: { first: DashboardTemplate["layout"]; withSecondary: boolean }) {
  const second = first === "ranking" ? "trend" : "ranking";
  return (
    <span className="av-template-preview" aria-hidden="true">
      <span className="av-template-preview__kpi" />
      {withSecondary ? <span className="av-template-preview__kpi" /> : null}
      {[first, second].map((kind) => (
        <span className={`av-template-preview__chart av-template-preview__chart--${kind}`} key={kind}>
          {kind === "trend" ? <Icon name="analysis" /> : first === "ranking"
            ? <i className="av-template-preview__donut" /> : <><span /><span /><span /></>}
        </span>
      ))}
      <span className="av-template-preview__table"><span /><span /><span /></span>
    </span>
  );
}

export function TemplatePicker({ templates, value, withSecondary, onChange }: {
  templates: DashboardTemplate[];
  value: DashboardTemplate;
  withSecondary: boolean;
  onChange: (template: DashboardTemplate) => void;
}) {
  const id = useId();
  return (
    <fieldset className="av-template-picker">
      <legend className="av-sr">{t("选择看板模板")}</legend>
      <div className="av-template-picker__options">
        {templates.map((template) => {
          const titleId = `${id}-${template.layout}-title`;
          const descriptionId = `${id}-${template.layout}-description`;
          return (
            <label className="av-panel av-panel--flat av-template-picker__card" key={template.layout}>
              <LayoutPreview first={template.layout} withSecondary={withSecondary} />
              <span className="av-template-picker__heading">
                <span className="av-template-picker__title" id={titleId}>{template.title}</span>
                <input type="radio" name={id} value={template.layout} checked={value.layout === template.layout}
                  aria-labelledby={titleId} aria-describedby={descriptionId} onChange={() => onChange(template)} />
              </span>
              <span className="av-template-picker__description" id={descriptionId}>{template.description}</span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
