"use client";

/** 实体图数据域（GraphRAG · 图谱页「实体图」模式）：GET /api/kg 载荷（按所选论文）→
 *  类型筛选（纯前端投影层，不重发请求）→ 选中实体的详情（抽屉懒加载）。
 *  active=false 时不发请求、投影为 null——默认的引用图视图零额外请求；
 *  切回引用图时画布数据置空，G6 实例随之销毁（见 useGraphCanvas 的 effect 清理）。 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { KgEntityDetail, KgEntityType, KgPayload } from "@/lib/api";
import { fetchKg, fetchKgEntity } from "@/lib/api";
import { projectKg, toggleKgShown } from "./kgProject";

export function useKgData(active: boolean, pickedIds: string[]) {
  const [payload, setPayload] = useState<KgPayload | null>(null);
  const [shown, setShown] = useState<KgEntityType[] | null>(null);   // null = 未筛选（全显示）
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<KgEntityDetail | null>(null);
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
      setPayload(null);
      setSelectedId(null);
      setLoading(true);
    }
    setErr("");
    fetchKg({ paperIds: paperKey ? paperKey.split(",") : undefined })
      .then((p) => {
        if (dead) return;
        loadedKey.current = paperKey;
        setPayload(p);
        setLoading(false);
      })
      .catch((e) => {
        if (dead) return;
        setErr(`实体图加载失败：${String(e)}`);
        setLoading(false);
      });
    return () => { dead = true; };
  }, [active, paperKey]);

  useEffect(() => {
    if (!selectedId) { setDetail(null); setDetailErr(""); return; }
    let dead = false;
    setDetail(null);
    setDetailErr("");
    fetchKgEntity(selectedId)
      .then((d) => { if (!dead) setDetail(d); })
      .catch((e) => { if (!dead) setDetailErr(String(e)); });
    return () => { dead = true; };
  }, [selectedId]);

  const types = useMemo(() => (shown ? new Set<KgEntityType>(shown) : null), [shown]);
  const graph = useMemo(
    () => (active && payload ? projectKg(payload, types) : null), [active, payload, types]);
  const node = useMemo(
    () => payload?.nodes.find((n) => n.id === selectedId) ?? null, [payload, selectedId]);
  const toggleType = (t: KgEntityType) => setShown((s) => toggleKgShown(s, t));

  return {
    payload, graph, shown, toggleType,
    selectedId, setSelectedId, node, detail, detailErr, loading, err, setErr,
  };
}
