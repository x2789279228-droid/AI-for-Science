"use client";

/**
 * 星图时间机（时序生态第 4 步）：双滑块年份窗 + 播放/暂停 + 区间/累计模式 + 重置 + 统计行。
 * - 播放：约 420ms/年推进上界；累计模式（起点钉在最早年）/区间模式（保持窗宽推进）
 * - 状态语义：[null, null] = 默认全显（与今天渲染一致）；加载后向上汇报边界与统计
 * - 视觉：--stage-bg/--stage-ring/--stage-glow 舞台令牌（四皮肤已过对比度门禁，不新增令牌）
 */
import { useEffect, useRef, useState } from "react";

export interface TmWindowStats {
  visible: number;
  total: number;
  papersVisible: number;
  refsVisible: number;
}

export default function TimeMachine({
  minYear, maxYear, range, onRange, stats,
}: {
  minYear: number | null;
  maxYear: number | null;
  range: [number | null, number | null];
  onRange: (r: [number | null, number | null]) => void;
  stats: TmWindowStats | null;
}) {
  const [playing, setPlaying] = useState(false);
  const [cumulative, setCumulative] = useState(true);   // true=累计模式（起点钉最早年）
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  // 播放推进：累计模式上界 +1/420ms；区间模式整窗平移（窗宽保持）
  useEffect(() => {
    if (!playing || minYear == null || maxYear == null) return;
    const span = (range[0] ?? minYear) == null ? 0
      : Math.max(0, (range[1] ?? maxYear) - (range[0] ?? minYear));
    timer.current = setInterval(() => {
      const lo = range[0] ?? minYear;
      const hi = range[1] ?? maxYear;
      if (hi >= maxYear) {
        setPlaying(false);
        return;
      }
      const nHi = hi + 1;
      const nLo = cumulative ? minYear : Math.max(minYear, nHi - span);
      onRange([nLo, nHi]);
    }, 420);
    return () => { if (timer.current) clearInterval(timer.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, cumulative, minYear, maxYear]);   // range 由闭包读取（避免 interval 重置打断节奏）

  const reset = () => {
    setPlaying(false);
    onRange([null, null]);
  };

  if (minYear == null || maxYear == null || minYear > maxYear) return null;

  const lo = range[0] ?? minYear;
  const hi = range[1] ?? maxYear;
  const isDefault = range[0] == null && range[1] == null;

  return (
    <div className="time-machine" data-testid="time-machine">
      <button className="chip tm-btn" data-testid="tm-play" style={{ cursor: "pointer" }}
        title={playing ? "暂停时间机" : "播放：约 420ms/年"}
        onClick={() => setPlaying((v) => !v)}>
        {playing ? "⏸" : "▶"}
      </button>
      <button className={`chip tm-btn ${cumulative ? "accent" : ""}`} data-testid="tm-mode"
        style={{ cursor: "pointer" }}
        title={cumulative ? "累计模式：点亮后保持可见" : "区间模式：保持窗宽平移"}
        onClick={() => setCumulative((v) => !v)}>
        {cumulative ? "累计" : "区间"}
      </button>
      <div className="tm-sliders">
        <label className="tm-row">
          <span className="tm-year" data-testid="tm-min-label">{lo}</span>
          <input type="range" data-testid="tm-min" min={minYear} max={maxYear} value={lo}
            onChange={(e) => {
              const v = Number(e.target.value);
              onRange([Math.min(v, hi), hi]);
            }} />
        </label>
        <label className="tm-row">
          <span className="tm-year" data-testid="tm-max-label">{hi}</span>
          <input type="range" data-testid="tm-max" min={minYear} max={maxYear} value={hi}
            onChange={(e) => {
              const v = Number(e.target.value);
              setPlaying(false);
              onRange([lo, Math.max(v, lo)]);
            }} />
        </label>
      </div>
      <button className="chip tm-btn" data-testid="tm-reset" style={{ cursor: "pointer" }}
        title="重置为默认视图（全部年份）" onClick={reset}>↺</button>
      <span className="tm-stats" data-testid="tm-stats">
        {isDefault
          ? `全部年份 · ${stats ? stats.visible : "—"}/${stats ? stats.total : "—"} 星`
          : `${lo}–${hi} · 可见 ${stats ? stats.visible : "—"}/${stats ? stats.total : "—"}`}
      </span>
    </div>
  );
}
