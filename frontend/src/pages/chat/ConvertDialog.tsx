// 三合一转化弹窗（复刻 Picus ConvertReportDialog 并融合 Avelis 特色）：
// 支持：1) 导出报告（PDF / HTML / Markdown，简报或含完整依据）；2) 固定到共享看板；3) 转为定时任务（带 CronPicker）。
import { useState } from "react";
import { useNavigate } from "react-router";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import { Button, Checkbox, Dialog, Field, Input, Notice, Segmented, useToast } from "../../ui";
import { CronPicker } from "../analysis/CronPicker";
import { convertChatRun, downloadApiFile, type ChatRun } from "./chatApi";

type ConvertTarget = "report" | "dashboard" | "schedule";
type ExportFormat = "pdf" | "html" | "md";

export interface ConvertDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  run: ChatRun;
  defaultTarget?: ConvertTarget;
  onPinDashboard?: () => void;
}

export function ConvertDialog({
  open,
  onOpenChange,
  run,
  defaultTarget = "report",
  onPinDashboard,
}: ConvertDialogProps) {
  const navigate = useNavigate();
  const toast = useToast();
  const reportTitle = (run.report as { title?: string } | null)?.title || run.question.slice(0, 60);

  const [target, setTarget] = useState<ConvertTarget>(defaultTarget);
  const [title, setTitle] = useState(reportTitle);
  const [format, setFormat] = useState<ExportFormat>("pdf");
  const [fullAudience, setFullAudience] = useState(false);
  const [cron, setCron] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async () => {
    setBusy(true);
    setError(null);
    try {
      if (target === "report") {
        const audience = fullAudience ? "full" : "brief";
        await downloadApiFile(
          `/api/analysis/runs/${encodeURIComponent(run.id)}/export?format=${format}&audience=${audience}`,
          `analysis-${run.id}${fullAudience ? "-full" : ""}.${format}`,
        );
        toast.success(t("报告已开始下载"));
        onOpenChange(false);
        return;
      }

      if (target === "dashboard" && onPinDashboard) {
        onOpenChange(false);
        onPinDashboard();
        return;
      }

      const res = await convertChatRun(run.id, {
        target,
        title: title.trim() || reportTitle,
        ...(target === "schedule" ? { schedule_cron: cron || null } : {}),
      });
      if (target === "schedule") {
        toast.success(t("已保存为定时任务"));
        onOpenChange(false);
        navigate("/analysis/tasks");
      } else {
        toast.success(t("已准备看板素材"), { description: res.title });
        onOpenChange(false);
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={t("转化与导出")}
      description={t("将当前分析沉淀为报告文件、共享看板卡片或定时任务")}
      size="md"
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={busy}>
            {t("取消")}
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void handleSubmit()}>
            <Icon name={target === "report" ? "download" : target === "dashboard" ? "chart" : "schedule"} small />
            {target === "report"
              ? t("导出报告")
              : target === "dashboard"
                ? t("固定到看板")
                : t("保存为定时任务")}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        <Segmented<ConvertTarget>
          value={target}
          onValueChange={(v) => {
            setTarget(v);
            setError(null);
          }}
          block
          options={[
            { value: "report", label: t("导出报告"), icon: <Icon name="file" small /> },
            { value: "dashboard", label: t("固定到看板"), icon: <Icon name="chart" small /> },
            { value: "schedule", label: t("定时任务"), icon: <Icon name="schedule" small /> },
          ]}
        />

        {error ? <Notice tone="danger">{error}</Notice> : null}

        {target === "report" ? (
          <div className="flex flex-col gap-3">
            <Field label={t("导出格式")}>
              <Segmented<ExportFormat>
                value={format}
                onValueChange={setFormat}
                options={[
                  { value: "pdf", label: "PDF" },
                  { value: "html", label: "HTML" },
                  { value: "md", label: "Markdown" },
                ]}
              />
            </Field>
            <Checkbox
              checked={fullAudience}
              onCheckedChange={(v) => setFullAudience(v === true)}
              label={t("附带依据（数据来源与查询明细）")}
              description={t("不勾选时导出面向决策者的简报版")}
            />
          </div>
        ) : null}

        {target === "dashboard" ? (
          <div className="flex flex-col gap-3">
            <Field label={t("标题")}>
              <Input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            </Field>
            <Notice tone="info">
              {t("固定到看板保留受治理口径与查询意图，看板读者按各自权限实时取数。")}
            </Notice>
          </div>
        ) : null}

        {target === "schedule" ? (
          <div className="flex flex-col gap-3">
            <Field label={t("任务名称")}>
              <Input
                value={title}
                maxLength={255}
                placeholder={reportTitle}
                onChange={(e) => setTitle(e.target.value)}
              />
            </Field>
            <Field label={t("什么时候运行")}>
              <CronPicker value={cron} onChange={setCron} />
            </Field>
            <p className="m-0 text-caption text-fg-tertiary">
              {t("定时运行时不会停下来等你确认依据，结果在“定时任务”里查看。")}
            </p>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}
