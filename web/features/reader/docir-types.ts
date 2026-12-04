/** DocIR 载荷类型（R12 自 app/reader/[id]/page.tsx 逐字迁出）：
 *  阅读器五视图共用的 DocIR 形状（outline/page 载荷 + 元数据 + TOC 条目）。
 *  纯类型模块——不含运行时逻辑。 */
export type ViewMode = "pdf" | "text" | "bilingual" | "compare" | "pdf-bilingual";

export interface Block {
  id: string; type: string; text: string; latex?: string | null; page: number;
  bbox: number[]; section_path: string; level?: number;
  section_id?: string;      // 模块三 A：块级章节锚（backfill_sections 派生，与 toc.id 对齐）
}
export interface Figure {
  id: string; page: number; caption: string; bbox?: number[]; image_path?: string;
}
export interface RefEntry { index: number; raw?: string; title?: string; arxiv_id?: string; doi?: string }
export interface Quality {
  text_coverage?: number; toc_depth?: number; formula_count?: number;
  table_count?: number; reference_parse_rate?: number | null; scanned_ratio?: number;
}
export interface DemoRawOrder { page: number; x0_order: number[] }
export interface TocEntry {
  level: number; title: string; page: number; appendix?: boolean;
  id?: string; parent_id?: string;   // 模块三 A：toc.id="s{n}"（_ensure_toc_ids 派生）
}
export interface DocIRMeta {
  title: string; arxiv_id: string; page_count: number;
  parse_engine?: string; route_mode?: string; parse_quality?: number;
  scanned?: boolean; long_doc?: boolean; scanned_pages?: number[];
  quality?: Quality;
  demo_raw_order?: DemoRawOrder;
  raw_orders?: Record<string, number[]>;   // 模块三 E：按页真实重排置换（键=0 基页码）
  parse_memory?: { peak_mb: number; samples: number };
  // 模块一：结构化元数据 / 附录 / 批切页降级记录
  authors?: { name: string; affiliation: string }[];
  abstract?: string;
  venue?: string;
  year?: number;
  doi?: string;
  meta_source?: string;
  appendix?: { start_page: number; sections: string[] };
  fallback_segments?: { start: number; end: number; reason: string }[];
  chunked?: { segments: number; mineru_ok: number };
}
export interface PagePayload { blocks: Block[]; tables: { id: string; page: number; markdown: string; headers?: string[]; rows?: string[][] }[]; figures: Figure[] }
export interface OutlinePayload {
  meta: DocIRMeta;
  toc: TocEntry[];
  references: RefEntry[];
  figures: Figure[];
  pages: number[];
  block_count: number;
  tables_count: number;
}

/** 展示块 = 原始块 + 阅读顺序还原标注（order-restore.ts 产出）。 */
export type DisplayBlock = Block & { rawIdx?: number; orderMode?: "demo" | "recorded" | "simulated" };
