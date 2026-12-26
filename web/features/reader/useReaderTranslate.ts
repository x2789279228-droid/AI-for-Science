"use client";

/** 阅读器翻译域（R12 自 reader 页逐字迁出，4.7 + 模块三 F/G/P1/P0-2 导出）：
 *  译文缓存（按方向）、本页/单块/整篇翻译（整篇可中断续译）、悬停即译、
 *  悬停浮窗状态。动态上下文（id/page/blockCount/view/askConfirm）经 latest-ref
 *  读取——调用时机与原内联闭包等价。 */
import { useEffect, useRef, useState } from "react";
import { TranslationEntry, fetchTranslation, streamTranslate } from "@/lib/api";
import { useIsland } from "@/lib/island";
import { lsGet, lsSet } from "@/lib/storage";

/** t_delta → 译文条目。保真字段只在服务端下发时带上（旧行/开关关不下发 → 不显示「待核对」）。
 *  V9：alignment（句级对齐载荷）同口径透传——不下发时条目无该键，句级联动静默关闭。 */
type DeltaLike = {
  text: string; format_ok: boolean;
  fidelity_ok?: boolean | null; fidelity_warnings?: TranslationEntry["fidelity_warnings"];
  alignment?: TranslationEntry["alignment"];
};
function toEntry(d: DeltaLike): TranslationEntry {
  return {
    text: d.text, format_ok: d.format_ok,
    ...(d.fidelity_ok !== undefined ? { fidelity_ok: d.fidelity_ok } : {}),
    ...(d.fidelity_warnings !== undefined ? { fidelity_warnings: d.fidelity_warnings } : {}),
    ...(d.alignment !== undefined ? { alignment: d.alignment } : {}),
  };
}

export interface TranslateOpts {
  id: string;
  page: number;
  blockCount: number;
  askConfirm: (opts: { title: string; desc: string; confirmLabel?: string; danger?: boolean }) => Promise<boolean>;
}

export function useReaderTranslate(opts: TranslateOpts) {
  const optsRef = useRef(opts);
  optsRef.current = opts;
  const island = useIsland();

  const [trans, setTrans] = useState<Record<string, TranslationEntry>>({});
  const [translating, setTranslating] = useState<{ done: number; total: number } | null>(null);
  // Round4 模块三：翻译方向（英→中 默认 / 中→英）——中文论文按标题自动定向，可手动切换；
  // 切换即清缓存重拉（复合缓存键 zh|academic / en|academic 两套独立缓存互不覆盖）
  const [transLang, setTransLang] = useState<"zh" | "en">("zh");
  const [translatingAll, setTranslatingAll] = useState(false);            // G：整篇翻译
  const [autoHover, setAutoHover] = useState(false);                       // P1：悬停即译开关
  const [hoverTrans, setHoverTrans] = useState<{ x: number; y: number; bid: string } | null>(null); // F
  const abortRef = useRef<AbortController | null>(null);                  // 在途翻译流的中断句柄（整篇 / 整页 / 单块共用；同一时刻只有一条在跑）
  const hoverTimer = useRef<number | null>(null);

  useEffect(() => {
    setAutoHover(lsGet("hover_auto_translate") === "1");
  }, []);
  const toggleAutoHover = () => {
    setAutoHover((v) => {
      lsSet("hover_auto_translate", v ? "0" : "1");
      return !v;
    });
  };

  // 卸载即中断在途翻译并清掉悬停计时器：离开阅读器后请求原本会在后台一路跑完
  // （翻译 = LLM 调用，只落缓存不进任何人的视野），进度吐司也一直挂着。
  // 此前只断整篇（abortRef 只归 translateAll 用）——整页 / 单块流照样跑完
  useEffect(() => () => {
    abortRef.current?.abort();
    if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
  }, []);

  // Round4：方向切换（或自动定向生效）/ 切换论文 → 清空当前译文并拉取该 (论文, 方向) 的缓存
  //（依赖与迁出前一致：[id, transLang]——id 在依赖里而不走 latest-ref，否则 hook 在已挂载状态下
  // 换论文不会重拉缓存）
  const { id } = opts;
  useEffect(() => {
    setTrans({});
    fetchTranslation(id, transLang).then(setTrans).catch(() => {});
  }, [id, transLang]);

  const translateOneBlock = (bid: string) => {
    if (translating) return;
    const ac = new AbortController();   // 单块流同样挂中断句柄（与整篇共用 abortRef：同一时刻只有一条流）
    abortRef.current = ac;
    streamTranslate(optsRef.current.id, { block_ids: [bid], lang: transLang }, {
      tDelta: (d) => {
        setTrans((prev) => ({ ...prev, [d.block_id]: toEntry(d) }));
        setTranslating({ done: d.done, total: d.total });
      },
      final: () => setTranslating(null),
      error: (d) => { island.emit({ key: "trans", kind: "error", title: "翻译失败", detail: d.message }); setTranslating(null); },
      done: () => setTranslating(null),
    }, ac.signal).catch((e) => {
      if (e instanceof DOMException && e.name === "AbortError") return;   // 卸载中断：静默，不打失败吐司
      island.emit({ key: "trans", kind: "error", title: "翻译请求失败", detail: String(e) }); setTranslating(null);
    }).finally(() => { if (abortRef.current === ac) abortRef.current = null; });
  };

  // ---- 模块三 F：悬停翻译——hover ≥500ms 只读缓存；点按触发单块翻译；
  //      P1「悬停即译」（autoHover 开关）----
  const onBlockEnter = (e: React.MouseEvent, bid: string) => {
    if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
    const x = e.clientX;
    const y = e.clientY;
    hoverTimer.current = window.setTimeout(() => {
      setHoverTrans({ x, y, bid });
      if (autoHover && !trans[bid] && !translating) translateOneBlock(bid);
    }, 500);
  };
  const onBlockLeave = () => {
    if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
  };

  const translatePage = () => {
    if (translating) return;
    const { id, page } = optsRef.current;
    setTranslating({ done: 0, total: 0 });
    const ac = new AbortController();   // 页级流挂中断句柄：卸载/中断不再让 SSE 在后台跑完
    abortRef.current = ac;
    island.emit({ key: "trans-page", kind: "progress", title: `翻译第 ${page} 页中`,
      indeterminate: true });
    streamTranslate(id as string, { page: page - 1, lang: transLang }, {
      tDelta: (d) => {
        setTrans((prev) => ({ ...prev, [d.block_id]: toEntry(d) }));
        setTranslating({ done: d.done, total: d.total });
        island.emit({ key: "trans-page", kind: "progress", title: `翻译第 ${page} 页中`,
          detail: `${d.done}/${d.total} 块`,
          progress: d.total ? d.done / d.total : undefined, indeterminate: !d.total });
      },
      final: () => setTranslating(null),
      error: (d) => { island.emit({ key: "trans-page", kind: "error", title: "翻译失败", detail: d.message }); setTranslating(null); },
      done: () => { setTranslating(null);
        island.emit({ key: "trans-page", kind: "success", title: `第 ${page} 页翻译完成` }); },
    }, ac.signal).catch((e) => {
      if (e instanceof DOMException && e.name === "AbortError") {
        // 中断（卸载等）也要收掉 progress 吐司——progress 态没有 ttl，不替换会一直挂着
        island.emit({ key: "trans-page", kind: "info", title: `第 ${page} 页翻译已停止`,
          detail: "已完成块已落缓存,重试即续译" });
        setTranslating(null);
        return;
      }
      island.emit({ key: "trans-page", kind: "error", title: "翻译请求失败", detail: String(e) }); setTranslating(null);
    }).finally(() => { if (abortRef.current === ac) abortRef.current = null; });
  };

  // ---- 模块三 G：整篇翻译（缓存续译 + AbortController 断流即停） ----
  const translateAll = async () => {
    if (translating || translatingAll) return;
    const { id, blockCount, askConfirm } = optsRef.current;
    const total = blockCount ?? 0;
    if (!(await askConfirm({
      title: "整篇翻译",
      desc: `整篇翻译约 ${total} 个块 + 表格/图注（已译块自动跳过 · 公式块不译 · 可随时停止，已完成块落缓存续译）。开始？`,
      confirmLabel: "开始",
    }))) return;
    setTranslatingAll(true);
    const ac = new AbortController();
    abortRef.current = ac;
    island.emit({ key: "trans-all", kind: "progress", title: "整篇翻译进行中",
      detail: "已完成块落缓存,可中断续译", progress: 0 });
    streamTranslate(id as string, { include_extras: true, lang: transLang }, {
      tDelta: (d) => {
        setTrans((prev) => ({ ...prev, [d.block_id]: toEntry(d) }));
        setTranslating({ done: d.done, total: d.total });
        island.emit({ key: "trans-all", kind: "progress", title: "整篇翻译进行中",
          detail: `${d.done}/${d.total} 块`,
          progress: d.total ? d.done / d.total : undefined, indeterminate: !d.total });
      },
      final: () => setTranslating(null),
      error: (d) => {
        island.emit({ key: "trans-all", kind: "error", title: "翻译失败", detail: d.message });
        setTranslating(null); setTranslatingAll(false); abortRef.current = null;
      },
      done: () => { setTranslating(null); setTranslatingAll(false); abortRef.current = null;
        island.emit({ key: "trans-all", kind: "success", title: "整篇翻译完成",
          detail: "公式块不译,占位符已校验" }); },
    }, ac.signal).catch((e) => {
      if (!(e instanceof DOMException && e.name === "AbortError")) {
        island.emit({ key: "trans-all", kind: "error", title: "翻译请求失败", detail: String(e) });
      } else {
        island.emit({ key: "trans-all", kind: "info", title: "整篇翻译已停止",
          detail: "已完成块已落缓存,重试即续译" });
      }
      setTranslating(null);
      setTranslatingAll(false);
      abortRef.current = null;
    }).finally(() => {
      // 兜底复位：无论流以何种方式结束（done / error / EOF 无终帧 / 请求抛错 / 中断），
      // 进度态与中断句柄都必须归零——此前 error 路径漏复位，一次失败把后续翻译全部挡死。
      setTranslating(null);
      setTranslatingAll(false);
      if (abortRef.current === ac) abortRef.current = null;
    });
  };

  const stopTranslateAll = () => abortRef.current?.abort();

  return {
    trans, transLang, setTransLang, translating, translatingAll,
    translatePage, translateOneBlock, translateAll, stopTranslateAll,
    autoHover, toggleAutoHover, hoverTrans, setHoverTrans,
    onBlockEnter, onBlockLeave,
  };
}
