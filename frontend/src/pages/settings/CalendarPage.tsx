// 业务日历（ADR 0014 第 4 点）：周末、节假日与调休上班日，日历折算据此给出工作日折算。管理员维护，其他人只读。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, unwrap } from "../../api/client";
import { errorText, useAction } from "../../api/hooks";
import { Banner, DateInput, Hint, Icon, PaneHeader, Pill, QueryState, useMessage } from "../../components/ui";
import { t } from "../../i18n";
import { SettingsHeader, useRoles } from "../../layout/Shell";

const WEEKDAYS = [t("周一"), t("周二"), t("周三"), t("周四"), t("周五"), t("周六"), t("周日")]; // Python weekday：周一为 0
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** 文本框里的日期：按换行、逗号、空格分隔，去重排序；不合法的单独列出，不悄悄丢掉。 */
function parseDates(text: string): { dates: string[]; bad: string[] } {
  const items = text.split(/[\s,，、]+/).map((s) => s.trim()).filter(Boolean);
  const ok = (s: string) => DATE.test(s) && !Number.isNaN(Date.parse(`${s}T00:00:00Z`))
    && new Date(`${s}T00:00:00Z`).toISOString().slice(0, 10) === s;
  return { dates: [...new Set(items.filter(ok))].sort(), bad: items.filter((s) => !ok(s)) };
}

function CalendarDates({ label, addLabel, text, onChange, editable, dates, bad, conflict }: {
  label: string; addLabel: string; text: string; onChange: (value: string) => void;
  editable: boolean; dates: string[]; bad: string[]; conflict?: string;
}) {
  const writeDates = (next: string[]) => onChange([...next, ...bad].join("\n"));
  return <fieldset className="av-calendar__group">
    <legend className="av-label inline-flex items-center gap-1.5">{label}<span className="av-caption">{t("{{count}} 天", { count: dates.length })}</span></legend>
    {dates.length > 0 && <div className="av-calendar__days">
      {dates.map((date) => editable
        ? <button key={date} type="button" className="av-btn av-btn--secondary av-btn--sm av-num" aria-label={t("移除 {{date}}", { date })}
          onClick={() => writeDates(dates.filter((day) => day !== date))}>{date}<Icon name="close" small /></button>
        : <span className="av-num" key={date}>{date}</span>)}
    </div>}
    {editable && <>
      <DateInput label={addLabel} placeholder={addLabel} value="" clearable={false} style={{ maxWidth: 300 }}
        onChange={(day) => { if (day && !dates.includes(day)) writeDates([...dates, day]); }} />
      <details className="av-disclosure">
        <summary>{t("批量编辑日期")}</summary>
        <textarea className="av-textarea av-mono" aria-label={t("批量编辑：{{label}}", { label })} rows={4}
          placeholder={t("YYYY-MM-DD，每行一个")} aria-invalid={bad.length > 0 || !!conflict}
          value={text} onChange={(e) => onChange(e.target.value)} />
      </details>
    </>}
    {bad.length > 0 && <span className="av-help av-help--danger">{t("无法识别：{{items}}", { items: bad.slice(0, 5).join(t("、")) })}</span>}
    {conflict && <span className="av-help av-help--danger">{conflict}</span>}
  </fieldset>;
}

export function CalendarPage() {
  const roles = useRoles();
  const isAdmin = roles.has("admin");
  const calendar = useQuery({ queryKey: ["business-calendar"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/settings/business-calendar", { signal })) });
  const [weekend, setWeekend] = useState<number[]>([5, 6]);
  const [holidays, setHolidays] = useState("");
  const [workdays, setWorkdays] = useState("");
  const [message, setMessage] = useMessage();
  // 读到服务端的日历并填进表单后才能保存：加载中或读取失败时保存，会用默认值覆盖已有的节假日与调休
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    if (!calendar.data) return;
    setWeekend(calendar.data.weekend_days ?? [5, 6]);
    setHolidays((calendar.data.holidays ?? []).join("\n"));
    setWorkdays((calendar.data.workdays ?? []).join("\n"));
    setLoaded(true);
  }, [calendar.data]);
  const h = parseDates(holidays), w = parseDates(workdays);
  const both = h.dates.filter((d) => w.dates.includes(d));
  const valid = !h.bad.length && !w.bad.length && !both.length;
  const savedWeekend = [...(calendar.data?.weekend_days ?? [5, 6])].sort().join(",");
  const savedHolidays = [...(calendar.data?.holidays ?? [])].sort().join("\n");
  const savedWorkdays = [...(calendar.data?.workdays ?? [])].sort().join("\n");
  const dirty = Boolean(
    calendar.data &&
      ([...weekend].sort().join(",") !== savedWeekend ||
        h.dates.join("\n") !== savedHolidays ||
        w.dates.join("\n") !== savedWorkdays ||
        h.bad.length > 0 ||
        w.bad.length > 0),
  );
  const save = useAction(() => unwrap(api.PUT("/api/settings/business-calendar", {
    body: { weekend_days: [...weekend].sort(), holidays: h.dates, workdays: w.dates } })), ["business-calendar"]);

  return (
    <div className="av-fill">
      <SettingsHeader current="calendar">
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--primary" disabled={!isAdmin || !loaded || !dirty || !valid || save.isPending}
            aria-busy={save.isPending} onClick={() => save.mutate(undefined, {
              onSuccess: () => setMessage({ ok: true, text: t("已保存业务日历") }),
              onError: (e) => setMessage({ ok: false, text: errorText(e) }) })}>{save.isPending ? t("保存中…") : t("保存")}</button>
        </div>
      </SettingsHeader>
      <div className="av-scroll">
        <div className="av-workspace av-calendar-workspace">
          <section className="av-pane">
            <PaneHeader title={<>{t("业务日历")} <Hint text={t("分析里的日历折算按它计算节假日与工作日；未配置时只按自然日折算，节假日记为未知")} /></>}>
              {calendar.data ? <Pill tone={calendar.data.configured ? "ok" : "warn"}>{calendar.data.configured ? t("已配置") : t("未配置")}</Pill> : null}
            </PaneHeader>
            <QueryState query={calendar} rows={3}>{() => <div className="av-calendar">
              <fieldset className="av-calendar__group" disabled={!isAdmin}>
                <legend className="av-label">{t("周末")}</legend>
                <div className="av-calendar__days">
                  {WEEKDAYS.map((label, day) => <button type="button" key={day} className="av-calendar__day"
                    aria-pressed={weekend.includes(day)} onClick={() => setWeekend(weekend.includes(day)
                      ? weekend.filter((d) => d !== day) : [...weekend, day])}>{label}</button>)}
                </div>
              </fieldset>
              <div className="av-calendar__lists">
                <CalendarDates label={t("节假日")} addLabel={t("添加节假日")} text={holidays} onChange={setHolidays}
                  editable={isAdmin} dates={h.dates} bad={h.bad} />
                <CalendarDates label={t("调休上班日")} addLabel={t("添加调休上班日")} text={workdays} onChange={setWorkdays}
                  editable={isAdmin} dates={w.dates} bad={w.bad}
                  conflict={both.length ? t("同一天不能既是节假日又是上班日：{{items}}", { items: both.slice(0, 5).join(t("、")) }) : undefined} />
              </div>
              <Banner message={message} />
            </div>}</QueryState>
          </section>
        </div>
      </div>
    </div>
  );
}
