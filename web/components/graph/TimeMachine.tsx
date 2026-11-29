"use client";

/**
 * 星图时间机（时序生态第 4 步）：双滑块年份窗 + 播放/暂停 + 区间/累计模式 + 重置 + 统计行。
 * - 播放：约 420ms/年推进上界；累计模式（起点钉在最早年）/区间模式（保持窗宽推进）
 * - 默认状态（全区间）按播放：累计从 [minYear, minYear] 起；区间模式窗宽 max(3, round(span/3))
 * - 停止条件：上界到 maxYear、拖任一滑块、切模式、点重置、组件卸载
 * - 状态语义：[null, null] = 默认全显（与今天渲染一致）；加载后向上汇报边界与统计
 * - 视觉：--stage-bg/--stage-ring/--stage-glow 舞台令牌（.tm-year/.tm-stats 的颜色受
 *   scripts/audit_theme_contrast.py 的时间机检查项约束，只允许 --stage-ring/--stage-seal）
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
  // B1 修复：定时器每帧从 ref 读最新区间/回调——此前 range 被闭包捕获，按下播放
  // 那一刻的区间被定格（默认状态第一帧即停；拖窄后播放每帧重发同一区间且不停）。
  const rangeRef = useRef(range);
  rangeRef.current = range;
  const onRangeRef = useRef(onRange);
  onRangeRef.current = onRange;

  // 播放推进：累计模式上界 +1/420ms；区间模式整窗平移（窗宽保持）。
  // range/onRange 经 ref 读取（避免 interval 被父组件重渲染打断节奏），故不入依赖。
  useEffect(() => {
    if (!playing || minYear == null || maxYear == null) return;
    // 默认状态（全区间）按播放时确定起点：累计从最早年单点起；区间模式取三分窗
    if (rangeRef.current[0] == null && rangeRef.current[1] == null) {
      if (cumulative) {
        onRangeRef.current([minYear, minYear]);
      } else {
        const width = Math.max(3, Math.round((maxYear - minYear) / 3));
        onRangeRef.current([minYear, Math.min(maxYear, minYear + width)]);
      }
    }
    timer.current = setInterval(() => {
      const cur = rangeRef.current;
      const lo = cur[0] ?? minYear;
      const hi = cur[1] ?? maxYear;
      if (hi >= maxYear) {
        setPlaying(false);
        return;
      }
      const nHi = hi + 1;
      const nLo = cumulative ? minYear : Math.max(minYear, nHi - Math.max(0, hi - lo));
      onRangeRef.current([nLo, nHi]);
    }, 420);
    return () => { if (timer.current) { clearInterval(timer.current); timer.current = null; } };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, cumulative, minYear, maxYear]);   // range/onRange 由 ref 读取

  const reset = () => {
    setPlaying(false);
    onRange([null, null]);
  };
  const toggleMode = () => {
    setPlaying(false);   // B1：切模式立即停止播放
    setCumulative((v) => !v);
  };

  if (minYear == null || maxYear == null || minYear > maxYear) return null;

  const lo = range[0] ?? minYear;
  const hi = range[1] ?? maxYear;
  const isDefault = range[0] == null && range[1] == null;

  return (
    <div className="time-machine" data-testid="time-machine">
      <button className="chip tm-btn" data-testid="tm-play" style={{ cursor: "pointer" }}
        aria-pressed={playing} aria-label={playing ? "暂停时间机" : "播放时间机"}
        title={playing ? "暂停时间机" : "播放：约 420ms/年"}
        onClick={() => setPlaying((v) => !v)}>
        <span aria-hidden="true">{playing ? "⏸" : "▶"}</span>
      </button>
      <button className={`chip tm-btn ${cumulative ? "accent" : ""}`} data-testid="tm-mode"
        style={{ cursor: "pointer" }}
        aria-pressed={cumulative} aria-label={cumulative ? "切换到区间模式" : "切换到累计模式"}
        title={cumulative ? "累计模式：点亮后保持可见" : "区间模式：保持窗宽平移"}
        onClick={toggleMode}>
        {cumulative ? "累计" : "区间"}
      </button>
      <div className="tm-sliders">
        <label className="tm-row">
          <span className="tm-year" data-testid="tm-min-label">{lo}</span>
          <input type="range" data-testid="tm-min" min={minYear} max={maxYear} value={lo}
            aria-label="起始年份" aria-valuetext={`${lo} 年`}
            onChange={(e) => {
              setPlaying(false);   // B1：拖任一滑块立即停止播放
              const v = Number(e.target.value);
              onRange([Math.min(v, hi), hi]);
            }} />
        </label>
        <label className="tm-row">
          <span className="tm-year" data-testid="tm-max-label">{hi}</span>
          <input type="range" data-testid="tm-max" min={minYear} max={maxYear} value={hi}
            aria-label="结束年份" aria-valuetext={`${hi} 年`}
            onChange={(e) => {
              setPlaying(false);
              const v = Number(e.target.value);
              onRange([lo, Math.max(v, lo)]);
            }} />
        </label>
      </div>
      <button className="chip tm-btn" data-testid="tm-reset" style={{ cursor: "pointer" }}
        aria-label="重置为默认视图" title="重置为默认视图（全部年份）" onClick={reset}>
        <span aria-hidden="true">↺</span>
      </button>
      <span className="tm-stats" data-testid="tm-stats" aria-live="polite">
        {isDefault
          ? `全部年份 · ${stats ? stats.visible : "—"}/${stats ? stats.total : "—"} 星`
          : `${lo}–${hi} · 可见 ${stats ? stats.visible : "—"}/${stats ? stats.total : "—"}`}
      </span>
    </div>
  );
}
