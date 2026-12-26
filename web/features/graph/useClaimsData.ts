"use client";

/** 论断图数据域（V2 论断图谱 · 图谱页「论断图」模式）：清单 + 冲突面（按所选论文）→
 *  极性筛选（纯前端投影层，不重发请求）→ 选中论断的详情（抽屉懒加载，关系边并入画布）。
 *  active=false 时不发请求、投影为 null——默认的引用图视图零额外请求（不发任何 /api/claims）；
 *  切回引用图时画布数据置空，G6 实例随之销毁（见 useGraphCanvas 的 effect 清理）。 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { ClaimConflict, ClaimDetail, ClaimItem, ClaimPolarity } from "@/lib/api";
import { fetchClaim, fetchClaimConflicts, fetchClaims } from "@/lib/api";
import { projectClaims, togglePolarityShown } from "./claimsProject";

export function useClaimsData(active: boolean, pickedIds: string[]) {
  const [list, setList] = useState<ClaimItem[] | null>(null);
  const [conflicts, setConflicts] = useState<ClaimConflict[]>([]);
  const [shown, setShown] = useState<string[] | null>(null);   // null = 未筛选（全显示）
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ClaimDetail | null>(null);
  const [detailErr, setDetailErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const paperKey = pickedIds.join(",");
  // 当前载荷所属的论文集合：同一集合内切走再切回不清屏（走接口缓存，不闪「加载中」）
  const loadedKey = useRef<string | null>(null);

  useEffect(() => {
    if (!active) return;
    let dead = false;
    if (loadedKey.current !== paperKey) {
      setList(null);
      setSelectedId(null);
      setLoading(true);
    }
    setErr("");
    // 清单与冲突面并行拉取；后端 paper_id 只收单篇，多篇选择由投影层按清单过滤（见 fetchClaims）
    Promise.all([
      fetchClaims({ paperIds: paperKey ? paperKey.split(",") : undefined }),
      fetchClaimConflicts(),
    ])
      .then(([ls, cs]) => {
        if (dead) return;
        loadedKey.current = paperKey;
        setList(ls);
        setConflicts(cs);
        setLoading(false);
      })
      .catch((e) => {
        if (dead) return;
        setErr(`论断图加载失败：${String(e)}`);
        setLoading(false);
      });
    return () => { dead = true; };
  }, [active, paperKey]);

  useEffect(() => {
    if (!selectedId) { setDetail(null); setDetailErr(""); return; }
    let dead = false;
    setDetail(null);
    setDetailErr("");
    fetchClaim(selectedId)
      .then((dt) => { if (!dead) setDetail(dt); })
      .catch((e) => { if (!dead) setDetailErr(String(e)); });
    return () => { dead = true; };
  }, [selectedId]);

  const polarities = useMemo(() => (shown ? new Set<string>(shown) : null), [shown]);
  const graph = useMemo(
    () => (active && list ? projectClaims(list, { conflicts, detail, polarities }) : null),
    [active, list, conflicts, detail, polarities]);
  // 选中项：清单优先；画布上点到的清单外邻接论断（随关系边牵入）用画布节点兜底成清单形状，
  // 保证抽屉照常打开（证据 / 关系来自详情懒加载，清单外字段如实为 0 / 未知极性）。
  const node = useMemo(() => {
    if (!selectedId) return null;
    const inList = list?.find((c) => c.id === selectedId);
    if (inList) return inList;
    const onCanvas = graph?.nodes.find((n) => n.paper_id === selectedId);
    return onCanvas
      ? { id: selectedId, text_norm: onCanvas.title, polarity: "" as ClaimPolarity,
          paper_id: "", support_count: 0, conflict_count: 0, last_seen: 0 }
      : null;
  }, [list, graph, selectedId]);
  // 冲突清单里与选中论断相关的对（抽屉「冲突」分区；画布外点清单行也能看到）
  const nodeConflicts = useMemo(
    () => (selectedId
      ? conflicts.filter((c) => c.src_claim_id === selectedId || c.dst_claim_id === selectedId)
      : []), [conflicts, selectedId]);
  const togglePolarity = (t: string) => setShown((s) => togglePolarityShown(s, t));

  return {
    list, conflicts, graph, shown, togglePolarity,
    selectedId, setSelectedId, node, nodeConflicts, detail, detailErr, loading, err, setErr,
  };
}
