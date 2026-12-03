"use client";

/**
 * 阅读器书架(/reader 索引页):收纳库内全部论文,点击书封进入 /reader/[id]。
 * - 已解析 → 书卡(surface-2 平面底,版本 chip + 页数/arXiv id + 续读进度条)
 * - 解析中 → surface-3 置灰书卡占位,不可点击(诚实态)
 * - 续读进度读 localStorage rdpos:{id}(模块三 C 的既有存档),书卡底部进度条
 */
import { useEffect, useState } from "react";
import Link from "next/link";
import { listPapers } from "@/lib/api";
import type { Paper } from "@/lib/api";
import { Reader } from "@/components/icons";
import { useShell } from "@/components/ShellContext";

interface ShelfBook {
  paper: Paper;
  savedPage?: number;   // 续读页码(1 基,来自 rdpos 存档)
}

export default function ReaderShelfPage() {
  const [papers, setPapers] = useState<Paper[]>([]);
  const [books, setBooks] = useState<ShelfBook[]>([]);
  const [loading, setLoading] = useState(true);
  const { docMode } = useShell();
  const isGeneral = docMode === "general";

  useEffect(() => {
    // 双模式：书架只摆当前模式的文档
    listPapers(false, isGeneral ? "general" : "paper").then((ps) => {
      setPapers(ps);
      // 续读进度在客户端 localStorage(模块三 C 存档),挂载后读取避免水合不一致
      setBooks(ps.map((p) => {
        try {
          const saved = JSON.parse(localStorage.getItem(`rdpos:${p.id}`) || "null");
          return { paper: p, savedPage: saved?.page > 1 ? saved.page : undefined };
        } catch { return { paper: p }; }
      }));
      setLoading(false);
    }).catch(() => setLoading(false));
  }, [isGeneral]);

  const parsed = books.filter((b) => b.paper.parsed);
  const parsing = books.filter((b) => !b.paper.parsed);

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>书架</h1>
            <span className="page-sub">
              {parsed.length} 本可读{parsing.length > 0 ? ` · ${parsing.length} 本解析中` : ""}
            </span>
          </div>
        </div>

        {loading && <div className="card"><p className="kv">加载书架中…</p></div>}

        {!loading && books.length === 0 && (
          <div className="card card-in">
            <p className="sh-empty-title">书架空空</p>
            <p className="kv">先到「文献库」上传一份 PDF,解析完成后这里会摆上你的第一本书。</p>
          </div>
        )}

        {parsed.length > 0 && (
          <div className="sh-shelf">
            {parsed.map((b, i) => {
              const p = b.paper;
              const total = p.page_count || 0;
              const frac = b.savedPage && total ? Math.min(1, b.savedPage / total) : 0;
              return (
                <Link key={p.id} href={`/reader/${p.id}`} className="card card-lift card-in sh-book"
                  style={{ ["--i" as string]: i }}
                  title={`${p.title || p.id} · 共 ${total} 页`}>
                  <span className="sh-book-head">
                    <span className="chip">
                      {isGeneral ? "PDF" : (p.version || p.year || "PDF")}</span>
                  </span>
                  <span className="sh-book-title">{p.title || "(未命名)"}</span>
                  <span className="sh-book-meta num">
                    {/* 双模式：arXiv id 仅学术文献渲染 */}
                    {!isGeneral && p.arxiv_id ? `arXiv:${p.arxiv_id.split("v")[0]} · ` : ""}{total} 页
                  </span>
                  {frac > 0 ? (
                    <>
                      <span className="progress sh-book-progress" aria-hidden>
                        <i style={{ width: `${Math.round(frac * 100)}%` }} />
                      </span>
                      <span className="sh-book-read kv">续读 p{b.savedPage}/{total}</span>
                    </>
                  ) : (
                    <span className="sh-book-read kv">从第一页开始 →</span>
                  )}
                </Link>
              );
            })}
          </div>
        )}

        {parsing.length > 0 && (
          <>
            <h2 className="sh-parsing-title">解析中(暂不可读)</h2>
            <div className="sh-shelf">
              {parsing.map((b, i) => (
                <div key={b.paper.id} className="card card-in sh-book sh-book-unreadable"
                  style={{ ["--i" as string]: i }}
                  title="解析完成后可阅读">
                  <span className="sh-book-head"><span className="chip">…</span></span>
                  <span className="sh-book-title">{b.paper.title || "(解析中…)"}</span>
                  <span className="sh-book-read kv"><Reader size={12} /> 解析中…</span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
