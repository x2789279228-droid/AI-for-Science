"use client";

/**
 * PDF 锚定画布：渲染指定论文页，并在 bbox（归一化 0-1）位置画高亮框。
 * 引用点击溯源的可见部分（评分表：「点击回答里的引用，跳到原文高亮」）。
 *
 * worker 部署在 public/pdf.worker.min.mjs（由 node_modules/pdfjs-dist/build 复制，
 * 升级 pdfjs-dist 版本后需重新复制，保持离线演示可用）。
 *
 * 渲染竞态防护（P1-5：旧实现两次异步 render 写同一可见 canvas → 黑屏/花屏）：
 * ① render token（tokenRef）作废过期异步流；② 旧 renderTask.cancel()；
 * ③ 先渲染到**离屏 canvas**，完成后一次性 drawImage 上屏（原子，无中途清屏）。
 *
 * 模块三 B0 加固：
 * - doc 缓存（LRU 3 篇）：旧实现每次翻页/换视图都整份重取 PDF + getDocument；
 *   跨视图联动（块级定位/前后章跳转）会放大该开销，故缓存文档级句柄，翻页只 getPage。
 * - 大文件按需 Range 加载（pdf.js 只取当前页所需字节，22MB 扫描件首屏不再等整份下载）；
 *   服务端不可变缓存 + 浏览器 force-cache 回退，重复打开同一篇零下载。
 * - TextLayer（pdfjs 4.x TextLayer 类）：透明文本覆盖层，使 PDF 视图原生可选取词
 *   （划词翻译的数据基础）；viewport 用 CSS 像素（canvas 是 2x 超采样显示为 width）。
 *
 * v4 展示层：颜色/边框/圆角迁入 reader.css 的 .rd-canvas/.rd-anchor/.rd-hl/.rd-hotspot；
 * 内联 style 只保留动态坐标/尺寸与契约要求的 bboxPulse 动画、--scale-factor 变量。
 */
import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { API } from "@/lib/api";
import { useFitWidth } from "@/features/reader/useFitWidth";

interface Props {
  paperId: string;
  page: number;              // 1 基人读页码
  bbox?: number[];           // [x0, y0, x1, y1] 归一化坐标
  width?: number;            // 画布 CSS 宽度 px（不传则自适应父容器内容宽）
  onMouseUp?: () => void;    // 取词翻译挂点（选区由父组件经 window.getSelection 读取）
  /** Round4 反向联动：可点击的块热点（bbox 归一化），点击回调块 id（PDF→译文方向） */
  blocks?: { id: string; bbox: number[] }[];
  onBlockClick?: (bid: string) => void;
  /** 子午星图 P5：注释层划线矩形（块级 bbox，多层淡金，只读展示） */
  highlights?: { id: string; bbox: number[]; quote?: string }[];
  /** P2-2 连续滚动：首页渲染后回报页高宽比（占位块按此估算高度；可选，不传行为不变） */
  onSize?: (widthPx: number, heightPx: number) => void;
}

// ---- 模块级 doc 缓存（跨组件实例共享；EvidenceModal/阅读器同篇复用） ----
const DOC_CACHE_MAX = 3;
const docCache = new Map<string, Promise<PDFDocumentProxy>>();   // 插入序即 LRU 序

async function getDoc(paperId: string): Promise<PDFDocumentProxy> {
  const hit = docCache.get(paperId);
  if (hit) {                                    // LRU touch：重插到尾部
    docCache.delete(paperId);
    docCache.set(paperId, hit);
    return hit;
  }
  const p = (async () => {
    const pdfjs = await import("pdfjs-dist");
    pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
    const url = `${API}/api/papers/${paperId}/pdf`;
    try {
      // 按需 Range：disableStream + disableAutoFetch 让 pdf.js 先拿文件头尾定位 xref，
      // 只为当前页请求 128KB 分块（服务端必须暴露 Accept-Ranges 并支持 206）。
      return await pdfjs.getDocument({
        url,
        rangeChunkSize: 128 * 1024,
        disableStream: true,
        disableAutoFetch: true,
      }).promise;
    } catch {
      // 代理剥离 Range/CORS 头等兼容场景：退回整份下载；服务端 immutable 缓存让重复打开零下载。
      const resp = await fetch(url, { cache: "force-cache" });
      if (!resp.ok) throw new Error(`PDF HTTP ${resp.status}`);
      const data = await resp.arrayBuffer();
      return await pdfjs.getDocument({ data }).promise;
    }
  })();
  docCache.set(paperId, p);
  p.catch(() => docCache.delete(paperId));      // 失败不缓存（下次重试）
  while (docCache.size > DOC_CACHE_MAX) {       // 淘汰最旧（不含刚插入的）
    const oldest = docCache.keys().next().value;
    if (oldest === undefined || oldest === paperId) break;
    const oldP = docCache.get(oldest)!;
    docCache.delete(oldest);
    void oldP.then((d) => d.destroy()).catch(() => {});
  }
  return p;
}

export default function PdfAnchored({ paperId, page, bbox, width, onMouseUp,
                                      blocks, onBlockClick, highlights, onSize }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const autoW = useFitWidth(wrapRef, width == null, false);
  const w = width ?? autoW ?? 620;
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textLayerRef = useRef<HTMLDivElement>(null);
  const tokenRef = useRef(0);
  const taskRef = useRef<{ cancel(): void } | null>(null);   // 属性访问不触发 TS CFA 窄化
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);
  // B0 取词框偏移修复：pdf.js 4.x TextLayer 的字号/字距用 CSS 变量 --scale-factor 计算
  // （calc(var(--scale-factor) * Npx)），缺失时字号回落到继承值、透明取词框与画布错位。
  const [scaleFactor, setScaleFactor] = useState(1);
  const onSizeRef = useRef(onSize);
  onSizeRef.current = onSize;

  useEffect(() => {
    const myToken = ++tokenRef.current;
    let cancelled = false;
    let textLayer: { cancel(): void } | null = null;
    setError("");
    setReady(false);
    (async () => {
      try {
        const doc = await getDoc(paperId);       // 缓存命中：翻页零网络开销
        if (cancelled || myToken !== tokenRef.current) return;
        const pdfPage = await doc.getPage(Math.max(1, page));
        const base = pdfPage.getViewport({ scale: 1 });
        const scale = w / base.width;
        const viewport = pdfPage.getViewport({ scale: scale * 2 });   // 2x 渲染抗锯齿
        const layerViewport = pdfPage.getViewport({ scale });         // TextLayer 用 CSS 像素视口（非 2x）
        setScaleFactor(layerViewport.scale);   // 同步 --scale-factor（CSS 像素/PDF 单位），否则取词框字号错位
        onSizeRef.current?.(layerViewport.width, layerViewport.height);

        // 离屏渲染：完成后一次性上屏（旧任务先 cancel，杜绝双 render 竞争同一 2d 上下文）
        taskRef.current?.cancel();
        const off = document.createElement("canvas");
        off.width = viewport.width;
        off.height = viewport.height;
        const task = pdfPage.render({ canvasContext: off.getContext("2d")!, viewport });
        taskRef.current = task;
        await task.promise;
        if (cancelled || myToken !== tokenRef.current) return;

        const canvas = canvasRef.current;
        if (!canvas) return;
        canvas.width = off.width;
        canvas.height = off.height;
        canvas.getContext("2d")!.drawImage(off, 0, 0);
        setReady(true);

        // TextLayer：透明可选取词层（CSS 像素 viewport，与显示尺寸对齐）
        const layerDiv = textLayerRef.current;
        if (layerDiv) {
          const pdfjs = await import("pdfjs-dist");
          if (cancelled || myToken !== tokenRef.current) return;
          layerDiv.replaceChildren();
          const layer = new pdfjs.TextLayer({
            textContentSource: pdfPage.streamTextContent(),
            container: layerDiv,
            viewport: layerViewport,
          });
          textLayer = layer;
          await layer.render();
        }
      } catch (e) {
        if (!cancelled && myToken === tokenRef.current) {
          setError(e instanceof Error ? e.message : String(e));
        }
      }
    })();
    return () => {
      cancelled = true;
      taskRef.current?.cancel();   // 作废在飞的 render（RenderingCancelledException → 静默）
      textLayer?.cancel();         // 作废在飞的 TextLayer
    };
  }, [paperId, page, w]);

  const hasBbox = Array.isArray(bbox) && bbox.length === 4;

  return (
    <div ref={wrapRef} className="rd-pdf-wrap" style={{ width: w, maxWidth: "100%" }} onMouseUp={onMouseUp}>
      <canvas ref={canvasRef} className="rd-canvas" style={{ width: "100%" }}
        role="img" aria-label={`论文 PDF 第 ${page} 页`} />
      {/* 取词文本层：--scale-factor 必须由容器提供（pdf.js 4.x TextLayer 约定的 CSS 变量） */}
      <div ref={textLayerRef} className="textLayer" aria-hidden="true"
        style={{ ["--scale-factor" as string]: String(scaleFactor) } as CSSProperties} />
      {!ready && !error && (
        <p className="kv rd-pdf-note">
          渲染 PDF 第 {page} 页…
        </p>
      )}
      {error && (
        <p className="kv rd-pdf-note">PDF 渲染失败：{error}</p>
      )}
      {ready && hasBbox && (
        <div className="rd-anchor" style={{
          left: `${bbox![0] * 100}%`,
          top: `${bbox![1] * 100}%`,
          width: `${(bbox![2] - bbox![0]) * 100}%`,
          height: `${(bbox![3] - bbox![1]) * 100}%`,
          animation: "bboxPulse 1.6s ease-in-out 3",
        }} />
      )}
      {/* 子午星图 P5：注释划线矩形（多层淡金，块级 bbox） */}
      {(highlights ?? []).filter((hl) => hl.bbox?.length === 4).map((hl) => (
        <div key={hl.id} className="rd-hl" title={hl.quote ? `划线：${hl.quote.slice(0, 60)}` : "划线"}
          style={{
            left: `${hl.bbox[0] * 100}%`,
            top: `${hl.bbox[1] * 100}%`,
            width: `${(hl.bbox[2] - hl.bbox[0]) * 100}%`,
            height: `${(hl.bbox[3] - hl.bbox[1]) * 100}%`,
          }} />
      ))}
      {/* Round4 反向联动：块级透明热点（虚线极淡指示可点）→ onBlockClick(bid) */}
      {ready && (blocks ?? []).filter((b) => b.bbox?.length === 4).map((b) => (
        <div key={b.id} className="rd-hotspot" data-pdf-bid={b.id}
          role="button" tabIndex={0}
          onClick={() => onBlockClick?.(b.id)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" && e.key !== " ") return;
            e.preventDefault();
            onBlockClick?.(b.id);
          }}
          aria-label={`定位译文块 ${b.id}`}
          title="点击定位右侧译文块"
          style={{
            left: `${b.bbox[0] * 100}%`,
            top: `${b.bbox[1] * 100}%`,
            width: `${(b.bbox[2] - b.bbox[0]) * 100}%`,
            height: `${(b.bbox[3] - b.bbox[1]) * 100}%`,
          }} />
      ))}
    </div>
  );
}
