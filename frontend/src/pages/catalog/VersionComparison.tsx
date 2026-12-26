import { useEffect, useRef, useState } from "react";

import { useAsset, type Metric } from "../../api/hooks";
import { Drawer } from "../../components/ui";
import { t } from "../../i18n";
import type { HostActionHandlers } from "../../layout/hostContext";
import { AssetVersionsDiff } from "./AssetVersionsDiff";
import { MetricVersionsDiff } from "./MetricVersionsDiff";

type Pair = { entity: string; from: string; to: string };

export function useVersionComparison(section: string, id: string | undefined, metrics?: Metric[]) {
  const asset = useAsset(section === "assets" ? id : undefined);
  const metric = section === "metrics" && id ? metrics?.find(m => m.id === id) : undefined;
  const entity = metric ?? (section === "assets" && asset.data?.id === id ? asset.data : undefined);
  const [pair, setPair] = useState<Pair | null>(null);
  const active = useRef<Pair | null>(null);
  const close = () => { active.current = null; setPair(null); };
  useEffect(() => { active.current = null; setPair(null); }, [section, id]);
  const open: HostActionHandlers["openVersionDiff"] = args => {
    if (!entity || entity.id !== args.entity_id || args.entity_type !== (metric ? "metric" : "asset")) return;
    const versions = [...entity.versions].sort((a, b) => b.version_no - a.version_no);
    const find = (ref: number | string) => versions.find(v => v.id === ref || String(v.version_no) === String(ref));
    const to = args.to_version == null ? versions[0] : find(args.to_version);
    const from = args.from_version == null ? versions.find(v => v.version_no < (to?.version_no ?? 0)) : find(args.from_version);
    if (!from || !to || from.id === to.id) return;
    const next = { entity: entity.id, from: from.id, to: to.id };
    active.current = next;
    setPair(next);
    return () => {
      if (active.current !== next) throw new Error("Comparison closed");
      close();
    };
  };
  const drawer = pair && pair.entity === entity?.id ? (
    <Drawer key={JSON.stringify(pair)} title={t("版本对比")} width={820} onClose={close}>
      {metric ? <MetricVersionsDiff metric={metric} initial={pair} /> :
        asset.data ? <AssetVersionsDiff asset={asset.data} initial={pair} /> : null}
    </Drawer>
  ) : null;
  return { drawer, open: entity ? open : undefined };
}
