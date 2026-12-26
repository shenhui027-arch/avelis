import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { errorText } from "../../api/hooks";
import { useMessage } from "../../components/ui";
import { t } from "../../i18n";

type Skill = Schemas["SkillOut"];
type SkillSummary = Schemas["SkillSummaryOut"];
type SkillDetail = Schemas["SkillDetailOut"];

export function useSkillActions(isAdmin: boolean) {
  const qc = useQueryClient();
  const [message, setMessage] = useMessage();
  const pending = useRef(new Set<string>());
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [togglingIds, setTogglingIds] = useState<Set<string>>(() => new Set());

  const invalidateSkills = () => {
    void qc.invalidateQueries({ queryKey: ["skills", "summary"] });
    void qc.invalidateQueries({ queryKey: ["skills", "list"] });
    void qc.invalidateQueries({ queryKey: ["skills", "detail"] });
  };

  const toggleMutation = useMutation({
    mutationFn: ({ skillId, enabled }: { skillId: string; enabled: boolean; onFail?: (msg: string) => void }) =>
      unwrap(api.PUT("/api/skills/{skill_id}/enabled", {
        params: { path: { skill_id: skillId } },
        body: { enabled },
      })),
    onMutate: async ({ skillId, enabled }) => {
      setTogglingIds((prev) => new Set(prev).add(skillId));
      await Promise.all([
        qc.cancelQueries({ queryKey: ["skills", "summary"] }),
        qc.cancelQueries({ queryKey: ["skills", "list"] }),
        qc.cancelQueries({ queryKey: ["skills", "detail", skillId] }),
      ]);
      const prevLists = qc.getQueriesData<Skill[]>({ queryKey: ["skills", "list"] });
      const prevSummary = qc.getQueryData<SkillSummary>(["skills", "summary"]);
      const prevDetail = qc.getQueryData<SkillDetail>(["skills", "detail", skillId]);

      let wasEnabled: boolean | undefined = prevDetail?.enabled;
      if (wasEnabled === undefined) {
        for (const [, list] of prevLists) {
          const hit = list?.find((item) => item.id === skillId);
          if (hit) {
            wasEnabled = hit.enabled;
            break;
          }
        }
      }
      const delta = wasEnabled !== undefined && wasEnabled !== enabled ? (enabled ? 1 : -1) : 0;

      for (const [key, list] of prevLists) {
        if (!list) continue;
        qc.setQueryData<Skill[]>(
          key,
          list.map((item) => item.id === skillId
            ? { ...item, enabled, enabled_users: Math.max(0, item.enabled_users + delta) }
            : item),
        );
      }
      if (prevSummary && delta !== 0) {
        qc.setQueryData<SkillSummary>(["skills", "summary"], {
          ...prevSummary,
          enabled: Math.max(0, prevSummary.enabled + delta),
        });
      }
      if (prevDetail) {
        qc.setQueryData<SkillDetail>(["skills", "detail", skillId], {
          ...prevDetail,
          enabled,
          enabled_users: Math.max(0, prevDetail.enabled_users + delta),
        });
      }
      return { prevLists, delta, prevDetail, skillId };
    },
    onError: (err, vars, ctx) => {
      if (ctx) {
        // Two different skills may be in flight. Roll back only this skill.
        for (const [key, data] of ctx.prevLists) {
          const old = data?.find(item => item.id === ctx.skillId);
          if (!old) continue;
          qc.setQueryData<Skill[]>(key, now => now?.map(item => item.id === old.id
            ? { ...item, enabled: old.enabled, enabled_users: old.enabled_users } : item));
        }
        if (ctx.delta) qc.setQueryData<SkillSummary>(["skills", "summary"], now =>
          now && { ...now, enabled: Math.max(0, now.enabled - ctx.delta) });
        if (ctx.prevDetail !== undefined) qc.setQueryData(["skills", "detail", ctx.skillId], ctx.prevDetail);
      }
      const msg = errorText(err);
      setMessage({ ok: false, text: msg });
      vars.onFail?.(msg);
    },
    onSettled: (_data, _err, { skillId }) => {
      setTogglingIds((prev) => {
        const next = new Set(prev);
        next.delete(skillId);
        return next;
      });
      pending.current.delete(skillId);
      if (!pending.current.size) invalidateSkills();
    },
  });

  const handleToggle = (skillId: string, enabled: boolean, onFail?: (msg: string) => void) => {
    if (pending.current.has(skillId)) return;
    pending.current.add(skillId);
    setMessage(null);
    toggleMutation.mutate({ skillId, enabled, onFail });
  };

  async function handleApproveRow(skill: Skill) {
    if (!isAdmin || approvingId || skill.latest_status !== "pending") return;
    setApprovingId(skill.latest_version_id);
    setMessage(null);
    try {
      await unwrap(api.POST("/api/skills/versions/{version_id}/approve", {
        params: { path: { version_id: skill.latest_version_id } },
      }));
      invalidateSkills();
      setMessage({ ok: true, text: t("已通过并上架") });
    } catch (e) {
      setMessage({ ok: false, text: errorText(e) });
    } finally {
      setApprovingId(null);
    }
  }

  return { invalidateSkills, handleToggle, handleApproveRow, togglingIds, approvingId, message, setMessage };
}
