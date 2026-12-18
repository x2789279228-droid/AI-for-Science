"use client";

/** DocIR 按需加载（R12 自 reader 页逐字迁出）：paper 详情 + outline（含失败态/重试）
 *  + 按页正文（含相邻页预取）+ ?page= 深链。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Paper, fetchDocirOutline, fetchDocirPage, getPaper } from "@/lib/api";
import type { OutlinePayload, PagePayload } from "./docir-types";

export function useDocir(
  id: string, urlPage: number, onPaperLoaded: (p: Paper) => void,
) {
  // 详情回调经 latest-ref：effect 依赖保持原样（[id]），调用时取当次渲染闭包（等价原内联）
  const loadedCbRef = useRef(onPaperLoaded);
  loadedCbRef.current = onPaperLoaded;
  const [paper, setPaper] = useState<Paper | null>(null);
  const [paperErr, setPaperErr] = useState<string | null>(null);      // 详情加载失败原因（空=正常/加载中）
  const [paperRetry, setPaperRetry] = useState(0);                    // 重试计数 → 重跑详情拉取
  const [outline, setOutline] = useState<OutlinePayload | null>(null);
  const [outlineErr, setOutlineErr] = useState<string | null>(null);  // 大纲加载失败原因（空=正常/加载中）
  const [outlineRetry, setOutlineRetry] = useState(0);                // 重试计数 → 重跑 outline 拉取
  const [pageData, setPageData] = useState<PagePayload | null>(null);
  const [loadedPage, setLoadedPage] = useState(0);            // pageData 实际对应的 1 基页码（0=未加载；TOC 跨页定位的数据就绪门槛）
  const [pageLoading, setPageLoading] = useState(false);
  const pageSeqRef = useRef(0);                              // 翻页序号：快速翻页时旧页的晚到响应不得覆盖新页
  const [page, setPage] = useState(1);                       // 1 基人读页码

  // 按需加载：首屏 outline（几 KB 秒开）+ 当前页正文（含失败态/重试，与 outline 同风格）
  useEffect(() => {
    let alive = true;
    setPaperErr(null);
    getPaper(id as string).then((p) => {
      if (!alive) return;
      setPaper(p);
      loadedCbRef.current(p);
    }).catch((e) => {
      // 详情失败不影响 outline 兜底链路，但显式暴露错误供重试（不再静默 null 空转）
      if (alive) setPaperErr(e instanceof Error ? e.message : String(e));
    });
    return () => { alive = false; };
  }, [id, paperRetry]);

  // 大纲拉取（含失败态）：404/网络失败不再永久停在「加载大纲中…」——正文渲染依赖
  // outline（pages/meta/toc），失败时显式暴露错误并提供重试，不静默空转。
  useEffect(() => {
    let alive = true;
    setOutlineErr(null);
    fetchDocirOutline<OutlinePayload>(id as string)
      .then((d) => { if (alive) setOutline(d); })
      .catch((e) => {
        if (alive) setOutlineErr(e instanceof Error ? e.message : String(e));
      });
    return () => { alive = false; };
  }, [id, outlineRetry]);

  const fetchPage = useCallback((p: number) => {
    const seq = ++pageSeqRef.current;   // 序号守卫：快速翻页时旧请求晚到不得覆盖新页（页头 N 内容 M 错位）
    setPageLoading(true);
    fetchDocirPage<PagePayload>(id as string, p - 1)
      .then((d) => {
        if (seq !== pageSeqRef.current) return;   // 已被更新的翻页作废
        setPageData({ blocks: d.blocks ?? [], tables: d.tables ?? [], figures: d.figures ?? [] });
        setLoadedPage(p);   // 记录 pageData 实际对应的页码：TOC 跨页定位据此判定目标页数据是否就绪
        // 相邻页预取（性能修复）：当前页渲染即后台拉下一页，翻页秒开
        fetchDocirPage(id as string, p).catch(() => { /* 越界页预取失败静默 */ });
      })
      .finally(() => {
        if (seq === pageSeqRef.current) setPageLoading(false);   // 旧请求不得替新请求关 loading
      });
  }, [id]);

  useEffect(() => {
    if (outline) fetchPage(page);
  }, [outline, page, fetchPage]);

  useEffect(() => {
    if (urlPage > 0) setPage(urlPage);
  }, [urlPage]);

  return {
    paper, paperErr, paperRetry, setPaperRetry, outline, outlineErr, setOutlineRetry,
    pageData, loadedPage, pageLoading, page, setPage, fetchPage,
  };
}
