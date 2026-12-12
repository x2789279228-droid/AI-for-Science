"use client";

/** References 含金量面板（R13 自 reader 页逐字迁出，4.7 [n] + 模块四 P0-2）：
 *  手风琴 + 凑数引用可逆过滤 + 逐条（库内/意图/正文 ×N）chips，点击反向跳正文。 */
import { ChevronRight } from "@/components/icons";
import type { RefEntry } from "@/features/reader/docir-types";

export interface ReferencesPanelProps {
  visible: boolean;                       // view !== "pdf" && isPaperDoc && refs.length > 0
  refs: RefEntry[];
  open: boolean;
  onToggle: () => void;
  panelRef: React.MutableRefObject<HTMLDivElement | null>;
  highlightRef: number | null;
  onJump: (n: number) => void;
  libraryArxivIds: Set<string>;
  fullRefsIndex: Map<number, string[]>;
  refQuality: Record<number, {
    cls: string; intent?: string; weight: number; mention_count: number; examples: string[] }> | null;
  hideCheapRefs: boolean;
  onHideCheapRefs: () => void;
}

export default function ReferencesPanel(p: ReferencesPanelProps) {
  if (!p.visible) return null;
  return (
    <div className={`card acc rd-refs${p.open ? " open" : ""}`} ref={p.panelRef}>
      <h2 className="acc-trigger rd-acc-head">
        {/* 手风琴触发器用真 <button>（键盘可达 + aria-expanded）；外观沿用标题（reader.css） */}
        <button type="button" className="rd-acc-toggle"
          onClick={p.onToggle}
          aria-expanded={p.open}
          title={p.open ? "收起参考文献" : "展开参考文献"}>
          References（{p.refs.length} 条 · 点击条目跳到正文首个引用处）
          <span className="acc-caret"><ChevronRight size={12} /></span>
        </button>
        {p.refQuality && (
          <button type="button" className={`chip rd-chip-btn${p.hideCheapRefs ? " accent" : ""}`}
            aria-pressed={p.hideCheapRefs}
            onClick={(e) => { e.stopPropagation(); p.onHideCheapRefs(); }}
            title="可逆过滤：只隐藏「凑数引用」（权重 0.1）；无引用句的条目保持显示为中性态；再次点击恢复">
            {p.hideCheapRefs ? "已隐藏凑数（点击恢复）" : "隐藏凑数引用"}
          </button>
        )}
        {p.refQuality && (
          <span className="rd-ref-sum">
            实质 {Object.values(p.refQuality).filter((q) => q.cls === "substantive").length}
            · 背景 {Object.values(p.refQuality).filter((q) => q.cls === "background").length}
            · 凑数 {Object.values(p.refQuality).filter((q) => q.cls === "perfunctory").length}
          </span>
        )}
      </h2>
      <div className="acc-body"><div className="acc-inner rd-refs-list">
        {p.refs
          .filter((r) => !p.hideCheapRefs || p.refQuality?.[r.index]?.cls !== "perfunctory")
          .map((r) => {
            const inLib = r.arxiv_id && p.libraryArxivIds.has(r.arxiv_id.replace(/v\d+$/, ""));
            const cited = p.fullRefsIndex.get(r.index) ?? [];
            const q = p.refQuality?.[r.index];
            return (
              <div key={r.index} data-refidx={r.index}
                onClick={() => p.onJump(r.index)}
                onKeyDown={(e) => {
                  if (e.key !== "Enter" && e.key !== " ") return;
                  e.preventDefault();
                  p.onJump(r.index);
                }}
                role="button" tabIndex={0}
                title={q ? q.examples.join("\n——\n") : undefined}
                className={`rd-ref-row${p.highlightRef === r.index ? " on" : ""}`}>
                <b className="kv rd-ref-idx">[{r.index}]</b>
                <span className="rd-ref-title">
                  {r.title || r.raw || "（未解析出标题）"}
                </span>
                {q && (
                  <span className={`chip ${q.cls === "substantive" ? "ok" : q.cls === "perfunctory" ? "warn" : ""}`}
                    title={`含金量 ${q.weight}（${q.mention_count} 处引用句）`}>
                    {q.cls === "substantive" ? "实质" : q.cls === "background" ? "背景" : "凑数"}
                  </span>
                )}
                {q?.intent && (
                  <span className="chip"
                    title="出向引用意图（深挖工程 1b.1）">
                    {{ uses: "沿用", compares: "对比", critiques: "质疑",
                       background: "背景", perfunctory: "凑数" }[q.intent] ?? q.intent}
                  </span>
                )}
                {!q && p.refQuality && <span className="kv rd-ref-sum">无引用句</span>}
                {r.arxiv_id && <span className="chip">{r.arxiv_id}</span>}
                {inLib && <span className="chip ok">库内</span>}
                {cited.length > 0 && (
                  <span className="chip" title="正文出现次数（当前页）">
                    正文 ×{cited.length}
                  </span>
                )}
              </div>
            );
          })}
      </div></div>
    </div>
  );
}
