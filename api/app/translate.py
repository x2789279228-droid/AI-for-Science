"""block 级翻译服务（4.7 地基；4.4 的 translate_block 工具薄封装复用本模块）。

三道保障（评分表"全文翻译"设计点逐条落地）：
- 占位符保护：行内公式 $..$、`代码`、[n] 引用标记 → ⟦n⟧ 序号占位；译文回填后校验
  占位符完整在场，缺失/被翻译 → format_ok=False 并回退原文（绝不交付烂译文）
- 术语表优先：terminology 表命中术语先行占位（映射直接指向术语译法）→ 全文译法一致
- 缓存续译：translations 表按 (paper_id, block_id, lang) + src_hash 命中即跳过 LLM，
  翻到一半中断后重试秒级续跑
并发限流：ThreadPool(2) + 调用失败单次退避重试（方舟 429 实测经验）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from . import db
from .llm import client as llm
from .llm.prompts import resolve as _resolve
from .log import logger

# 公式（$$..$$ 优先于 $..$）/ 行内代码 / [n] 引用标记（学术论文数字引用）
_TOKEN_RES = [
    re.compile(r"\$\$.+?\$\$", re.DOTALL),
    re.compile(r"\$[^$\n]+?\$"),
    re.compile(r"`[^`\n]+?`"),
    re.compile(r"\[\d{1,3}(?:,\s*\d{1,3})*\]"),
]
_PLACE_RE = re.compile(r"⟦(\d{1,4})⟧")

# PDF 把数字拆开的形态（V9 修复）：整体占位，翻译改写不了——LLM 见到的是 ⟦n⟧，
# 回填原样还原。真实语料实测（25 篇 DocIR 全量扫描）：空格数位+\% 123 处、^{} 幂 69 处
# （有译文的 6 篇里 110 / 41 处，二轮真实译文复核里「源 15%（PDF 拆成 1 5 \%）→ 译 ⟦5%⟧」
# 就是这一类没被保护）；而「千分位 / 小数被换行拆开」同形态的几乎全是参考文献页码与
# 引用号（"…932–938.\n275"、"92,\n411, 412"），所以这两类加三重护栏：
# 整数部分限长 + lookbehind 排除「08415,\n2016」这类长数字的尾段与范围号（–938），
# 排除逗号续列表（…411, 412），并要求续行数位之后同一行还有字母（页码行是孤立数字）。
# 护栏代价：行尾恰好断在数字后的真拆分（"…3.\n5."、表格里的孤立 "1,\n755"）不保护——
# 宁可漏保（保真检查兜底）也不把页码粘进上一句。
_SPLIT_COMMA_NL = re.compile(
    r"(?<![\d\-–—])\d{1,2},[^\S\n]*\n[^\S\n]*\d{3}(?!\d)(?![^\S\n]*,)(?![^\S\n]*\d)(?=[^\S\n]*[A-Za-z])")
_SPLIT_DEC_NL = re.compile(
    r"(?<![\d\-–—])\d{1,3}\.[^\S\n]*\n[^\S\n]*\d{1,4}(?!\d)(?=[^\S\n]*[A-Za-z])")
# 空格拆开的数位（可含空格隔开的小数点）+ LaTeX 百分号：'1 5 \%'、'1 3 . 6 \%'。
# 百分号必须是反斜杠形态（纯 % 的空格数位形态语料里为 0，出现即误伤 "5, 10 %" 列表）；
# 小数点两侧必须有空格，否则 "16.4%" 这种正常小数会整段被占。
_SPACED_PCT = re.compile(r"\d(?:[^\S\n]+\d|[^\S\n]+\.[^\S\n]+\d)+[^\S\n]*\\%")
# LaTeX 幂残骸：数字 ^ { 至少含一个数位的花括号组 }（'2 ^ { 1 8 }'、'1 0 ^ { - 5 }'）。
# 花括号内无数字的（'5 ^ { \circ }' 度数）不占——译成「5°」是合法改写，保真检查认得出；
# 前导数字不跨换行（避免把上一行的 "64" 粘进幂占位符）。
_CARET_EXP = re.compile(r"\d(?:[^\S\n]*,?[^\S\n]*\d)*[^\S\n]*\^[^\S\n]*\{[^{}]*\d[^{}]*\}")
# 软连字符拆开的数位（'17­55'）：软连字符渲染不可见，回填后原样保留。
_SHY_DIGITS = re.compile(r"\d+\u00ad+\d+")
_SPLIT_NUM_RES = [_SPLIT_COMMA_NL, _SPLIT_DEC_NL, _SPACED_PCT, _CARET_EXP, _SHY_DIGITS]

_TRANSLATE_WORKERS = 2
_translate_lock = threading.Lock()


# ---------- 占位符保护 ----------

def protect(text: str, terms: list[dict] | None = None) -> tuple[str, dict[int, str]]:
    """原文 → 含 ⟦n⟧ 占位符的文本 + 序号→回填内容映射。

    terms：术语表命中项 [{"term","translation"}]，先行占位（回填内容=术语译法）；
    缺省自动查术语表。
    """
    if terms is None:
        terms = hit_terms(text)
    mapping: dict[int, str] = {}
    out = text
    counter = 0
    term_no: dict[str, int] = {}   # 同一术语多次出现共用一个占位符（回填同一译法）

    def _sub(m: re.Match) -> str:
        nonlocal counter
        counter += 1
        mapping[counter] = m.group(0)
        return f"⟦{counter}⟧"

    for t in terms or []:
        term = t.get("term", "")
        trans = t.get("translation", "")
        if not term or not trans:
            continue
        pat = _term_pattern(term)
        while True:
            m = pat.search(out)
            if not m or "⟦" in m.group(0):
                break
            if term not in term_no:
                counter += 1
                term_no[term] = counter
                mapping[counter] = trans
            out = out[:m.start()] + f"⟦{term_no[term]}⟧" + out[m.end():]
    for pattern in _TOKEN_RES:
        out = pattern.sub(_sub, out)
    for pattern in _SPLIT_NUM_RES:   # 拆分数字最后占（公式/引用先行，避免与 ⟦n⟧ 互相吞并）
        out = pattern.sub(_sub, out)
    return out, mapping


def restore(translated: str, mapping: dict[int, str]) -> tuple[str, bool]:
    """译文回填占位符；区分两类占位符：

    - **不在 mapping 里的 ⟦n⟧**（模型自发的占位符，通常对应原文里丢了括号的上标数字/引用，
      如原文 `...GPU 5.` 被模型按约定写成 `⟦5⟧`）：就地还原成占位符里的数字本身（`⟦5⟧`→`5`），
      不视为缺失、不判失败；
    - **mapping 里有而译文里缺的 ⟦n⟧**：占位符被翻译/丢失 → 仍返回 ("", False)，由调用方
      回退原文（format_ok=False）。
    回填顺序：先还原自发占位符为数字 → 再做 mapping 完整性比对 → 最后回填 mapping 内的占位符。"""
    def _unknown_to_digits(m: re.Match) -> str:
        return m.group(1) if int(m.group(1)) not in mapping else m.group(0)

    cleaned = _PLACE_RE.sub(_unknown_to_digits, translated)
    found = {int(n) for n in _PLACE_RE.findall(cleaned)}
    ok = found == set(mapping.keys())
    if not ok:
        return "", False

    def _sub(m: re.Match) -> str:
        return mapping.get(int(m.group(1)), m.group(0))

    return _PLACE_RE.sub(_sub, cleaned), True


def src_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------- 术语表 ----------

_ASCII_ALNUM = re.compile(r"[A-Za-z0-9]")


def _term_pattern(term: str) -> re.Pattern:
    r"""术语的匹配模式。

    纯 ASCII 术语（首/尾是字母或数字）要求该侧不是 ASCII 字母数字——否则术语 AI 会命中
    maintain / said / detail 里的 ai 子串，把整句拆成占位符；BERT 会命中 BERTology。
    标点 / 连字符 / 空白 / 汉字都算边界：(AI)、BERT-large、使用AI技术 仍然命中。
    Python 的 \b 在 Unicode 模式下把汉字算作 \w（「使用AI」会判无边界），故用环视。
    """
    pat = re.escape(term)
    if term and _ASCII_ALNUM.fullmatch(term[0]):
        pat = r"(?<![A-Za-z0-9])" + pat
    if term and _ASCII_ALNUM.fullmatch(term[-1]):
        pat += r"(?![A-Za-z0-9])"
    return re.compile(pat, re.IGNORECASE)


def hit_terms(text: str) -> list[dict]:
    """返回 text 命中的术语表条目（长术语优先）。"""
    terms = db.query("SELECT term, translation FROM terminology ORDER BY LENGTH(term) DESC")
    return [dict(t) for t in terms if t["term"] and _term_pattern(t["term"]).search(text)]


# ---------- LLM 翻译单块 ----------

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ZH2EN_BUILTIN = ("You are an academic translation engine (Chinese -> English). Translate "
                  "natural language only, keep ⟦n⟧ placeholders verbatim, follow the "
                  "terminology table, never add/omit claims. Output the translation only.")


def detect_lang(text: str) -> str:
    """粗粒度语言检测：CJK 字符占比 >8% 判 zh，否则 en（仅用于方向校验，非语言学断言）。"""
    if not text:
        return "en"
    cjk = len(_CJK_RE.findall(text))
    return "zh" if cjk / max(len(text), 1) > 0.08 else "en"


def cache_key(lang: str, mode: str) -> str:
    """复合缓存键 target_lang|mode。legacy 行（"zh"）读取时按 zh|academic 兼容命中，
    写入恒为复合键——UNIQUE(paper_id, block_id, lang) 天然隔离不同方向/档位。"""
    return f"{lang}|{mode}"


def _system_for(target_lang: str, mode: str) -> tuple[str, str]:
    """按方向选槽：en→zh 用 system_translate，zh→en 用 system_translate_zh2en；
    literal 档位在两个方向上追加直译指令（同一槽位内分化，避免槽位爆炸）。"""
    if target_lang == "en":
        system, pv = _resolve("translate", "system_translate_zh2en", _ZH2EN_BUILTIN)
    else:
        system, pv = _resolve("translate", "system_translate",
                              "你是学术文献翻译器。只译自然语言，⟦n⟧ 占位符原样保留；术语表优先；只输出译文。")
    if mode == "literal":
        system += "\n5. 直译档位：优先字面对应与句序，仅为保证目标语可读性作最小调整，禁止润色、扩写或意译。"
    return system, pv


def _llm_translate(protected: str, terms: list[dict],
                   target_lang: str = "zh", mode: str = "academic") -> str:
    system, pv = _system_for(target_lang, mode)
    term_txt = json.dumps([{ "term": t["term"], "translation": t["translation"]} for t in terms],
                          ensure_ascii=False) if terms else "（无）"
    last_err = ""
    for attempt in range(2):  # 单次退避重试（方舟限流实测）
        res = llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content":
                 f"术语对照表：{term_txt}\n\n待翻译段落：\n{protected}"}],
            temperature=0.1, max_tokens=1600, module="translate",
            audit_prompt=protected[:200], prompt_version=pv,
        )
        text = res.get("text", "").strip()
        if text:
            return text
        last_err = res.get("error", "empty")
        if attempt == 0:
            time.sleep(2.0)
    raise RuntimeError(f"translate_llm_failed:{last_err}")


# ---------- 缓存 ----------

def _cached(paper_id: str, block_id: str, lang: str, hash_: str,
            legacy: str | None = None) -> dict | None:
    """缓存命中（src_hash 校验原文未变）。legacy：兼容旧版裸 "zh" 行——升级到复合键
    后旧译文仍可命中，不为同一内容重复花 LLM 费用。"""
    cols = "text, format_ok, src_hash, fidelity_ok, fidelity_json, alignment_json"
    rows = db.query(
        f"SELECT {cols} FROM translations "
        "WHERE paper_id=? AND block_id=? AND lang=?",
        (paper_id, block_id, lang))
    if not rows and legacy:
        rows = db.query(
            f"SELECT {cols} FROM translations "
            "WHERE paper_id=? AND block_id=? AND lang=?",
            (paper_id, block_id, legacy))
    if rows and rows[0]["src_hash"] == hash_:   # 原文变了 → 旧译文失效，重译
        return dict(rows[0])
    return None


def _alignment_from_row(row) -> dict | None:
    """缓存行 → 句级对齐结果（V9 阅读器联动）；旧行/未检查（NULL）返回 None。

    row 兼容 dict 与 sqlite3.Row（读侧查询直接传行）。"""
    if isinstance(row, dict):
        raw = row.get("alignment_json")
    else:
        try:
            raw = row["alignment_json"]
        except (IndexError, KeyError):
            raw = None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) and parsed.get("pairs") is not None else None


def _fidelity_from_row(row: dict) -> dict | None:
    """缓存行 → 保真结果 {warnings, fidelity_ok}；旧行/未检查（NULL）返回 None。"""
    import json as _json
    ok, raw = row.get("fidelity_ok"), row.get("fidelity_json")
    if ok is None and raw is None:
        return None
    warnings: list[dict] = []
    if raw:
        try:
            parsed = _json.loads(raw)
            if isinstance(parsed, list):
                warnings = parsed
        except (ValueError, TypeError):
            warnings = []
    return {"warnings": warnings, "fidelity_ok": None if ok is None else bool(ok)}


def _store(paper_id: str, block_id: str, lang: str, text: str, hash_: str, ok: bool,
           fidelity: dict | None = None, alignment: dict | None = None) -> None:
    import json as _json
    with _translate_lock, db.tx() as c:
        c.execute(
            "INSERT INTO translations(paper_id,block_id,lang,text,src_hash,format_ok,"
            "fidelity_json,fidelity_ok,alignment_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(paper_id,block_id,lang) "
            "DO UPDATE SET text=excluded.text, src_hash=excluded.src_hash, "
            "format_ok=excluded.format_ok, fidelity_json=excluded.fidelity_json, "
            "fidelity_ok=excluded.fidelity_ok, alignment_json=excluded.alignment_json, "
            "created_at=excluded.created_at",
            (paper_id, block_id, lang, text, hash_, 1 if ok else 0,
             (None if fidelity is None else
              _json.dumps(fidelity.get("warnings", []), ensure_ascii=False)),
             None if fidelity is None else (1 if fidelity.get("fidelity_ok") else 0),
             None if alignment is None else
             _json.dumps(alignment, ensure_ascii=False), time.time()))


# ---------- DocIR 读取 ----------

def load_blocks(paper_id: str) -> dict:
    """DocIR 读取（与 docir 端点同源：DB docir_path 优先、数据目录回退——统一 404 判据）。"""
    from .rag.version_diff import load_docir_for

    data = load_docir_for(paper_id)
    if data is None:
        raise FileNotFoundError(f"docir_missing:{paper_id}")
    return data


def select_block_ids(docir: dict, *, page: int | None = None,
                     section: str | None = None, block_ids: list[str] | None = None,
                     include_extras: bool = False) -> list[str]:
    """选择需翻译的块：自然语言块（paragraph/heading）；按页 / 按章 / 显式清单。

    include_extras（模块三 P1）：纳入表格（markdown）与图注（caption）——伪块 id
    即 DocIR 的 t#/f#，译文缓存/读取与普通块同一套（translations.block_id）。"""
    out = []
    for b in docir.get("blocks", []):
        if b.get("type") not in ("paragraph", "heading") or not (b.get("text") or "").strip():
            continue
        if block_ids is not None and b["id"] not in block_ids:
            continue
        if page is not None and b.get("page") != page:
            continue
        if section is not None and not (b.get("section_path") or "").startswith(section):
            continue
        out.append(b["id"])
    if include_extras:
        want = set(block_ids) if block_ids is not None else None
        for t in docir.get("tables", []):
            if not (t.get("markdown") or "").strip():
                continue
            if want is not None and t["id"] not in want:
                continue
            if page is not None and t.get("page") != page:
                continue
            out.append(t["id"])
        for f in docir.get("figures", []):
            if not (f.get("caption") or "").strip():
                continue
            if want is not None and f["id"] not in want:
                continue
            if page is not None and f.get("page") != page:
                continue
            out.append(f["id"])
    return out


def _block_text(docir: dict, block_id: str) -> str:
    for b in docir.get("blocks", []):
        if b["id"] == block_id:
            return b.get("text") or ""
    for t in docir.get("tables", []):
        if t["id"] == block_id:
            return t.get("markdown") or ""
    for f in docir.get("figures", []):
        if f["id"] == block_id:
            return (f.get("caption") or "").strip()
    return ""


def current_src_hashes(docir: dict) -> dict[str, str]:
    """当前 DocIR 各块（含表格/图注伪块）源文本的 src_hash，供 /translation 过滤过期缓存。"""
    out: dict[str, str] = {}
    for b in docir.get("blocks", []):
        text = b.get("text") or ""
        if b.get("id") and text:
            out[b["id"]] = src_hash(text)
    for t in docir.get("tables", []):
        text = t.get("markdown") or ""
        if t.get("id") and text:
            out[t["id"]] = src_hash(text)
    for f in docir.get("figures", []):
        text = (f.get("caption") or "").strip()
        if f.get("id") and text:
            out[f["id"]] = src_hash(text)
    return out


# ---------- 批量入口 ----------

def translate_blocks(paper_id: str, block_ids: list[str], *, lang: str = "zh",
                     mode: str = "academic", progress=None, should_stop=None,
                     on_fidelity=None, on_alignment=None) -> dict:
    """批量翻译（缓存优先，未命中走限流并发）。progress(done,total,block_id,text,ok)。

    on_fidelity(block_id, fidelity | None)：每块保真结果的旁路回调（不改变 progress 位置
    参数签名——旧调用方零迁移；SSE 用它把 fidelity_ok/fidelity_warnings 放进 t_delta）。
    on_alignment(block_id, alignment | None)：每块句级对齐的旁路回调（V9 阅读器悬停联动；
    缓存命中回放库里的 alignment_json，旧行/开关关为 None）。
    lang/mode 共同构成缓存键（cache_key）；zh|academic 读侧兼容 legacy "zh" 行。
    should_stop() 返回 True 时提前停止（已完成部分已落缓存 → 续译天然成立）。
    """
    docir = load_blocks(paper_id)
    key = cache_key(lang, mode)
    legacy = "zh" if key == "zh|academic" else None
    total = len(block_ids)
    stats = {"done": 0, "cached": 0, "failed": 0, "format_bad": 0}
    if total == 0:
        return stats

    todo: list[str] = []
    for bid in block_ids:   # 先收割缓存（秒级续译）
        text = _block_text(docir, bid)
        if not text:
            continue
        hit = _cached(paper_id, bid, key, src_hash(text), legacy=legacy)
        if hit:
            stats["done"] += 1
            stats["cached"] += 1
            if on_fidelity is not None:
                on_fidelity(bid, _fidelity_from_row(hit))
            if on_alignment is not None:
                on_alignment(bid, _alignment_from_row(hit))
            if progress:
                progress(stats["done"], total, bid, hit["text"], bool(hit["format_ok"]))
        else:
            todo.append(bid)

    def _one(bid: str) -> None:
        text = _block_text(docir, bid)
        terms = hit_terms(text)
        protected, mapping = protect(text, terms)
        try:
            raw = _llm_translate(protected, terms, target_lang=lang, mode=mode)
            restored, ok = restore(raw, mapping)
            if not ok:
                restored, ok = text, False   # 占位符被翻译/丢失 → 回退原文，绝不交付烂译文
                with _translate_lock:
                    stats["format_bad"] += 1
            # V9 保真检查（纯规则零 LLM，≤20ms/块）：警告不阻断交付（format_ok 口径不动）
            # F3：translation_fidelity_check 关 = 不算、不写三列（fidelity_json/fidelity_ok/
            # alignment_json 保持 NULL——旧行口径）。
            from .config import settings as _settings
            fidelity = None
            alignment = None
            if _settings.translation_fidelity_check:
                fidelity = check_fidelity(text, restored, terms)
                alignment = align_sentences(text, restored)
                _store(paper_id, bid, key, restored, src_hash(text), ok,
                       fidelity=fidelity, alignment=alignment)
            else:
                _store(paper_id, bid, key, restored, src_hash(text), ok,
                       fidelity=None, alignment=None)
            # O3：译文产物的 V1 轻量契约（保真标志 + 源文指纹，无 claim 结构）——
            # 开关关/落库失败不阻断翻译；只在每块译文写一行 artifacts（translation）。
            try:
                from .config import settings as _s2
                if _s2.verification_manifest:
                    from .verification.light import seal_translation
                    aid, _res = seal_translation(
                        text=restored, fidelity=fidelity, src_hash=src_hash(text),
                        lang=lang, mode=mode, block_id=bid, paper_ids=[paper_id],
                        thread_id=f"translate:{paper_id}:{key}", model="",
                        prompt_version="", record=True)
                    with _translate_lock:
                        stats["artifact_ids"] = stats.get("artifact_ids", []) + [aid]
            except Exception as e:  # noqa: BLE001 —— 清单失败不阻断翻译
                logger.warning(f"译文清单落库失败: {type(e).__name__}: {e}", module="translate")
            with _translate_lock:
                stats["done"] += 1
                done, ok_flag = stats["done"], ok
            if on_fidelity is not None:
                on_fidelity(bid, fidelity)
            if on_alignment is not None:
                on_alignment(bid, alignment)
            if progress:
                progress(done, total, bid, restored, ok_flag)
        except Exception as e:  # noqa: BLE001 —— 单块失败不断链，如实计数
            with _translate_lock:
                stats["failed"] += 1
                done = stats["done"]
            logger.warning(f"translate block 失败: {type(e).__name__}: {e}", module="translate")
            if on_fidelity is not None:
                on_fidelity(bid, None)
            if on_alignment is not None:
                on_alignment(bid, None)
            if progress:
                progress(done, total, bid, "", False)

    if todo:
        with ThreadPoolExecutor(max_workers=_TRANSLATE_WORKERS) as pool:
            futures: list = []
            # 提交窗口 = 并发的 2 倍。此前整批在一瞬间全部入队，循环里的 should_stop()
            # 实际永远来不及生效：用户点了停止（或断开），剩下几百个块的 LLM 调用照跑不误
            window = _TRANSLATE_WORKERS * 2
            for i, bid in enumerate(todo):
                while len(futures) >= window:
                    futures.pop(0).result()          # 等最早的那个收尾，窗口前移
                    if should_stop is not None and should_stop():
                        break
                if should_stop is not None and should_stop():
                    break
                # 提交节奏限流：最多同时 2 个在飞（ThreadPool 已限），批内顺序提交
                futures.append(pool.submit(_one, bid))
                if i and i % 16 == 0:
                    time.sleep(0.3)   # 批间隔，避开连发限流
            for f in futures:
                f.result()
    return stats


def translate_selection(text: str, context: str = "", *, target_lang: str = "zh",
                        mode: str = "academic") -> dict:
    """划词翻译：上下文感知短译 + 术语命中提示。target_lang=en → 中→英学术短译。"""
    terms = hit_terms(text)
    protected, mapping = protect(text, terms)
    system, pv = _system_for(target_lang, mode)
    res = llm.chat(
        [{"role": "system", "content": system},
         {"role": "user", "content":
             (f"上下文（仅辅助理解，不翻译）：{context[:800]}\n\n" if context else "")
             + f"翻译以下选中文本：\n{protected}"}],
        temperature=0.1, max_tokens=400, module="translate_selection",
        audit_prompt=text[:200], prompt_version=pv,
    )
    raw = res.get("text", "").strip()
    if not raw:
        return {"translation": "", "term_hit": terms[0] if terms else None, "ok": False}
    out, ok = restore(raw, mapping)
    if not ok:
        return {"translation": text, "term_hit": terms[0] if terms else None,
                "ok": False, "reason": "placeholder_lost"}
    return {"translation": out, "term_hit": terms[0] if terms else None, "ok": True}


def _translation_row_view(r) -> dict:
    """缓存行 → 读侧字典。F3：fidelity_ok/fidelity_json 暴露；旧行（NULL）保持 null。"""
    import json as _json
    view = {"text": r["text"], "format_ok": bool(r["format_ok"])}
    row_keys = r.keys()
    fid_ok = r["fidelity_ok"] if "fidelity_ok" in row_keys else None
    fid_json = r["fidelity_json"] if "fidelity_json" in row_keys else None
    view["fidelity_ok"] = None if fid_ok is None else bool(fid_ok)
    if fid_json:
        try:
            view["fidelity_warnings"] = _json.loads(fid_json)
        except (ValueError, TypeError):
            view["fidelity_warnings"] = None
    else:
        view["fidelity_warnings"] = None
    # V9 句级对齐：缓存命中直接回放（阅读器悬停联动）；旧行/开关关保持 null
    view["alignment"] = _alignment_from_row(r)
    return view


def cached_translations(paper_id: str, lang: str = "zh", mode: str = "academic",
                        current_src_hashes: dict[str, str] | None = None) -> dict[str, dict]:
    """缓存译文读取：复合键行优先，zh|academic 无命中时回退 legacy "zh" 行（旧数据
    兼容）；两者都存在时复合键覆盖（同一块以新键重译过则以新译文为准）。

    current_src_hashes 传入时只返回 src_hash 与当前源块一致的行（防止源文本修复/重解析后
    旧译文连同旧 alignment 字符偏移被回放，切错新字符串）。
    """
    key = cache_key(lang, mode)
    out: dict[str, dict] = {}
    cols = "block_id, text, format_ok, fidelity_ok, fidelity_json, alignment_json, src_hash"

    def _put(r: dict) -> None:
        if current_src_hashes is not None:
            want = current_src_hashes.get(r["block_id"])
            if not want or r["src_hash"] != want:
                return
        out[r["block_id"]] = _translation_row_view(r)

    if key == "zh|academic":
        for r in db.query(
                f"SELECT {cols} FROM translations WHERE paper_id=? AND lang=?",
                (paper_id, "zh")):
            _put(r)
    for r in db.query(
            f"SELECT {cols} FROM translations WHERE paper_id=? AND lang=?",
            (paper_id, key)):
        _put(r)
    return out


# ---------- V9（纵向拓展方针）· 译文保真与句级对齐（纯规则，零 LLM，≤20ms/块） ----------

_NUM = re.compile(r"\d+(?:\.\d+)?%?")
# 引用标记：数字比对前整体排除（多键 [2, 19]、回填后的 ⟦HLW+20⟧、PDF 抽出的 LaTeX 残骸都算在内）；
# 括号内容限 24 字符以内——数学式里成对的方括号常横跨大段文字，一并排除会把真数字吞掉。
# ⟦x⟧ 是引用序号或作者-年份键（⟦HLW+20⟧）才整体排除；⟦2P⟧ 这种没回填的公式占位符留着，
# 数字照常参与比对。
_CITE_BRACKET = re.compile(r"\[[^\[\]]{0,24}\]")
# _strip_cites 里用：残骸已经换成占位符，长度按去掉占位符之后算
_CITE_BRACKET_JUNK = re.compile(r"\[[^\[\]]{0,80}\]")
_CITE_PLACEHOLDER = re.compile(r"⟦([^⟧]{0,24})⟧")
_CITE_INDEX_ONLY = re.compile(r"[\d,\s–\-]+")
# 作者-年份键：字母打头、后接 2–4 位年份，可用逗号并列
_CITE_AUTHOR_YEAR = re.compile(r"[A-Za-z][A-Za-z+–\-]*\d{2,4}(?:[,，\s]+[A-Za-z][A-Za-z+–\-]*\d{2,4})*")


def _is_cite_placeholder(content: str) -> bool:
    return bool(_CITE_INDEX_ONLY.fullmatch(content) or _CITE_AUTHOR_YEAR.fullmatch(content.strip()))


_LATEX_JUNK = re.compile(r"\\[a-zA-Z]+|[{}^+]")


def _latex_clean(text: str) -> str:
    """PDF 抽出的 LaTeX 残骸（\\mathrm、花括号、^{+}）：只为引用 / 数字比对清一遍，
    顺带把连续空白压成一个（残骸清掉后留下的一串空格会把引用键挤出长度上限；数位之间的
    单个空格保留，'1 0' 仍是两个数）。"""
    return re.sub(r"[ \t\f\r]+", " ", _LATEX_JUNK.sub("", str(text or "")))


def _drop_placeholders(text: str, cite_sink: list[str] | None = None) -> str:
    """⟦⟧ 占位符按**原始内容**判是不是引用：引用序号 / 作者-年份键整体去掉（收进 cite_sink），
    其余（公式占位符 ⟦2 ^ { 1 8 }⟧、没回填的 ⟦2P⟧）原样留着，数字照常参与比对。先清 LaTeX
    残骸再判的话，公式会变成纯数字 '2 1 8'，看着像引用序号。"""
    def _sub(m: re.Match) -> str:
        if _is_cite_placeholder(re.sub(r"\s+", " ", m.group(1)).strip()):
            if cite_sink is not None:
                cite_sink.append(m.group(1))
            return " "
        return f" {m.group(1)} "
    return _CITE_PLACEHOLDER.sub(_sub, text)


def _strip_cites(text: str) -> str:
    """数字比对前的预处理：去掉引用标记，LaTeX 残骸换成占位符「¤」（后面的数位拼接不能跨过残骸）。
    ⟦⟧ 占位符按原始内容判是不是引用——先换占位符的话 ⟦HLW+20⟧ 就认不出来了；方括号引用里
    的残骸不计长度。"""
    t = re.sub(r"[ \t\f\r]+", " ", _LATEX_JUNK.sub("¤", _drop_placeholders(text)))
    return _CITE_BRACKET_JUNK.sub(
        lambda m: " " if len(m.group(0)[1:-1].replace("¤", "").strip()) <= 24 else m.group(0), t)


def _cite_keys(text: str) -> Counter:
    """引用键多重集（归一：去空白与符号、小写）：[2, 19] 与 ⟦2,19⟧ 是同一键。"""
    keys: list[str] = []
    t = _latex_clean(_drop_placeholders(text, keys))
    keys += _CITE_BRACKET.findall(t)
    return Counter(k for k in (re.sub(r"[^0-9a-z]", "", x.lower()) for x in keys) if k)
_SUP_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
# F3：中英两套否定标记在**任一侧**文本里都检测（此前源只数中文、译只数英文 → 英→中
# 生产方向永不触发；中→英方向「非常/未来/无论」被误当否定）。按出现性判，不比词频。
_NEG_ZH = re.compile(r"不|未|无|非|没有|无法|并非|不是|毫无|未能|不要|不能|不会")
_NEG_EN = re.compile(r"\b(?:not|no|never|without|cannot|can't|doesn't|don't|didn't|"
                     r"isn't|aren't|wasn't|weren't|nor|neither|absent|lack|lacking|lacks|unable|"
                     r"avoid(?:s|ed|ing)?|agnostic|(?<=[A-Za-z]-)independent|independent\s+(?:of|from)"
                     r"|instead\s+of|rather\s+than)\b", re.IGNORECASE)
# 常见含否定字的非否定词：判否定前掩掉（F3 边界；修复二轮补「无缝 / 无数 / 不同」这类
# 译法里自然带出的否定字）。
_NON_NEG_ZH = ("非常", "未来", "无论", "除非", "不断", "不仅", "不久", "不少", "无非", "无比",
               "无缝", "无数", "非洲", "非凡", "未果", "未免", "无条件", "无损", "未成", "不同")
# 弱否定：agnostic / independent / avoid 译成「无关 / 而非」，或 lack / absent 译成「缺乏 / 缺席」——
# 两侧都算「有否定」（出现性），但不进核心计数，句数比较时各容一句。
# independent 只在 independent of / from 或 task-independent 这类连字符写法下是否定义
# （「independent heads」是「独立的」意思）。
_NEG_WEAK_ZH = ("无关", "避免")
_NEG_WEAK_EN = re.compile(r"\b(?:absent|lack(?:s|ing)?|unable|avoid(?:s|ed|ing)?|"
                          r"agnostic|(?<=[A-Za-z]-)independent|independent\s+(?:of|from)"
                          r"|instead\s+of|rather\s+than)\b", re.IGNORECASE)
# 「出现性」之外再比含否定的句子数（修复二轮）：删掉一处否定而别处还留着否定时，出现性判不出来。
# 只数核心标记——lack / absent 这类译文常写成不带否定字的动词（缺乏 / 缺席），数进去会误报。
_NEG_CORE_ZH = re.compile(r"不|未|无|非|没有|无法|并非|不是|毫无|未能|不能|不会")
_NEG_CORE_EN = re.compile(r"\b(?:not|never|without|cannot|can't|won't|n't|nor|neither|no)\b",
                          re.IGNORECASE)
_NON_NEG_EN = ("not only", "not just", "not merely", "No.", "Nos.", "yes/no")


def _mask_zh(text: str, mask_weak: bool = False) -> str:
    t = str(text or "")
    for w in _NON_NEG_ZH + (_NEG_WEAK_ZH if mask_weak else ()):
        t = t.replace(w, "□")
    return t


def _has_negation(text: str) -> bool:
    """任一侧文本是否出现否定（中英两套标记，含弱否定；出现性；中文先掩常见非否定词）。"""
    t = str(text or "")
    for w in _NON_NEG_EN:                   # 「Not only …」「yes/no」不是否定
        t = re.sub(re.escape(w), "□", t, flags=re.IGNORECASE)
    return bool(_NEG_ZH.search(_mask_zh(t)) or _NEG_EN.search(t)
                or any(w in t for w in _NEG_WEAK_ZH))


def _has_weak_negation(text: str) -> bool:
    t = str(text or "")
    return bool(_NEG_WEAK_EN.search(t)) or any(w in t for w in _NEG_WEAK_ZH)


def _neg_sentence_count(text: str) -> int:
    """含核心否定标记的句子数（弱否定不计）。"""
    t = str(text or "")
    for w in _NON_NEG_EN:
        t = re.sub(re.escape(w), "□", t, flags=re.IGNORECASE)
    masked = _mask_zh(t, mask_weak=True)
    return sum(1 for s in re.split(r"(?<=[。！？.!?])\s*", masked)
               if s and (_NEG_CORE_ZH.search(s) or _NEG_CORE_EN.search(s)))


# 实体：arXiv id / DOI / 量级数字 / 带连字符的复合名（strong）+ 全大写缩写 + 句首之外的首字母
# 大写词（plain，F3）。
_ENTITY_STRONG = re.compile(
    r"\b(?:arXiv:\d{4}\.\d{4,5}|10\.\d{4,}/[^\s]+|"
    r"[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9.]+)+|\b[A-Z]\d{2,}[A-Za-z]*\b|\d+(?:\.\d+)?\s*(?:k|K|M|B|b)\b)")
_ENTITY_ALLCAP = re.compile(r"\b[A-Z]{2,}[A-Za-z0-9]*\b")
_ENTITY_CAP_WORD = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)*\b")
# 学术文本里常被首字母大写的普通英文词：大写不等于专名（Conference / Learning / Table …）。
# 只影响 plain 一类（F3 起就是 medium）；arXiv id、DOI、带数字的名不受这张表影响。
_ENTITY_COMMON_WORDS_TEXT = """
a an the and or but if then else of in on at to from by with within for as so than too very not no nor
neither either both each all any some many few more most other another such only own same this that these
those we our us you your he she it its they them their me my is are was were be been being have has had do
does did can could may might must shall should will would
learning machine neural international conference proceedings advances systems science research computer
computers vision pattern recognition information university department national american european chinese
english german french japanese russian spanish korean italian dutch arabic portuguese polish swedish danish
norwegian finnish czech hungarian romanian greek latin turkish hebrew hindi bengali urdu persian indonesian
vietnamese thai
january february march april may june july august september october november december feb mar apr jun jul
aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday
figure figures fig tab table tables section sections eq equation equations appendix algorithm algorithms
reference references abstract introduction related experiments experimental results conclusion conclusions
discussion acknowledgements acknowledgement supplementary
using based via towards toward through over under into onto across along among between behind beyond during
except per plus minus
new old large small long short high low big deep wide narrow strong weak hard soft simple complex general
specific special single double joint multi cross self pre post co fine full semi sub super upper lower inner
outer first second third last next previous following final initial main key early late recent
model models method methods approach approaches task tasks data dataset datasets training train test
testing inference network networks layer layers head heads token tokens word words sentence sentences sample
samples class classes point points step steps time times image images video videos text user users human
humans agent agents
zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million
billion trillion dozen
attention transformer transformers encoding decoder encoder embedding embeddings reinforcement supervised
unsupervised
paper papers preprint letter letters note notes technical report reports workshop workshops journal journals
volume pages page press springer ieee acm association computing linguistic linguistics computational
intelligence artificial natural language processing speech signal signals audio visual graphics robotics
automation control mechanics quantum physics chemistry biology mathematics statistics economics finance
medicine medical health education ethics law policy social history philosophy humanities engineering
technology technologies industry industrial business management design arts
error errors rate rates value values number numbers function functions matrix vector vectors
aim aims objective objectives purpose summary overview background motivation limitation limitations future
contributions contribution proposal
important significant novel efficient effective robust accurate fast slow best worst optimal maximum minimum
average mean total overall
also however moreover furthermore additionally nevertheless therefore thus hence whereas although though
while since because until unless instead meanwhile otherwise indeed namely
register registered enabled aware only free style sized scale level horizon disparity
end to of extended interpolating unified qualitative quantitative revisiting rethinking understanding
exploring exploiting beyond deep bidirectional generative discriminative pretraining representations
contextualized scalable improving optimizing analyzing evaluating benchmarking survey review short
parameters parameter encoder decoders
follow up called known shot well behaved tuning entropy dot product decoding enhanced bias variance range
actor critic face count state art stand alone retrieval augmented memory wise trained feature sequence genre
pixel space hyper connected frequency asymptotic permutation equivariant geometric dimensional sampling non
local real world quality resolution classifier dependent trade attribute conditioned higher order covariance
top down white box form policy mask driven centric bottom open domain destructive
"""
_ENTITY_COMMON_WORDS = frozenset(_ENTITY_COMMON_WORDS_TEXT.split())
# 缩写 / 通用名词的合法译法：译文里出现其一（小写比对）即视为保留。
_ENTITY_ZH_EQUIV = {
    "url": ("url", "链接", "网址"), "lm": ("lm", "语言模型"), "nlp": ("nlp", "自然语言处理"),
    "gpu": ("gpu", "显卡", "图形处理器"), "cpu": ("cpu", "处理器"), "tpu": ("tpu", "张量处理器"),
    "flops": ("flops", "flop", "浮点"), "flop": ("flops", "flop", "浮点"),
    "tab": ("表",), "table": ("表",), "tables": ("表",), "fig": ("图",), "figure": ("图",),
    "figures": ("图",), "sec": ("节",), "section": ("节",), "sections": ("节",), "eq": ("式",),
    "equation": ("式",), "equations": ("式",), "appendix": ("附录",), "algorithm": ("算法",),
    "algorithms": ("算法",), "ref": ("文献",), "refs": ("文献",), "references": ("参考文献",),
    "no": ("号", "第"), "et": ("等",), "al": ("等",),
    "english": ("英",), "french": ("法",), "german": ("德",), "chinese": ("中", "汉"),
    "japanese": ("日",), "spanish": ("西",), "russian": ("俄",), "korean": ("韩"),
    "arabic": ("阿拉伯",), "portuguese": ("葡",), "italian": ("意",), "dutch": ("荷"),
    "latin": ("拉丁",), "polish": ("波",),
    "omega": ("ω", "Ω"), "alpha": ("α", "Α"), "beta": ("β", "Β"), "gamma": ("γ", "Γ"),
    "delta": ("δ", "Δ"), "epsilon": ("ε", "Ε"), "zeta": ("ζ", "Ζ"), "eta": ("η", "Η"),
    "theta": ("θ", "Θ"), "iota": ("ι", "Ι"), "kappa": ("κ", "Κ"), "lambda": ("λ", "Λ"),
    "mu": ("μ", "Μ"), "nu": ("ν", "Ν"), "xi": ("ξ", "Ξ"), "omicron": ("ο", "Ο"),
    "pi": ("π", "Π"), "rho": ("ρ", "Ρ"), "sigma": ("σ", "Σ"), "tau": ("τ", "Τ"),
    "phi": ("φ", "Φ"), "chi": ("χ", "Χ"), "psi": ("ψ", "Ψ"),
    "gaussian": ("高斯",), "bayesian": ("贝叶斯",), "euclidean": ("欧几里得", "欧氏"),
    "fourier": ("傅里叶",), "laplacian": ("拉普拉斯",),
    "euler": ("欧拉",), "gauss": ("高斯",), "newton": ("牛顿",), "lagrangian": ("拉格朗日",),
    "hamiltonian": ("哈密顿",), "poisson": ("泊松",), "bernoulli": ("伯努利",),
    "taylor": ("泰勒",), "cauchy": ("柯西",), "hilbert": ("希尔伯特",),
}
_MONTH_NUM = {"january": "1", "february": "2", "march": "3", "april": "4", "may": "5", "june": "6",
              "july": "7", "august": "8", "september": "9", "october": "10", "november": "11",
              "december": "12", "jan": "1", "feb": "2", "mar": "3", "apr": "4", "jun": "6", "jul": "7",
              "aug": "8", "sep": "9", "sept": "9", "oct": "10", "nov": "11", "dec": "12"}
_MONTH_ZH = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")


def _name_like(part: str) -> bool:
    """复合名的一部分像「名字」：带数字、全大写（≥2 字母）或驼峰（Net / DiT）。"""
    return bool(re.search(r"\d", part)) or (part.isupper() and len(part) >= 2) or bool(
        re.search(r"[a-z][A-Z]", part))


def _entities(text: str) -> tuple[set[str], set[str]]:
    """返回 (strong_entities, plain_entities)。"""
    s = str(text or "")
    strong = set(_ENTITY_STRONG.findall(s))
    plain = set(_ENTITY_ALLCAP.findall(s))
    for m in _ENTITY_CAP_WORD.finditer(s):
        before = s[:m.start()].rstrip()
        if not before or before[-1] in ".!?。！？":
            plain.discard(m.group(0))
            continue
        plain.add(m.group(0))
    return strong, plain


def _pdf_glued(word: str) -> bool:
    """PDF 把行内公式的单字母粘到了下一个词上（Llayers / Pparameters = L layers / P parameters）。"""
    return bool(re.fullmatch(r"[A-Z][a-z]{3,}", word)) and word[1:].lower() in _ENTITY_COMMON_WORDS


def _hyphen_name(entity: str) -> bool:
    """带连字符的人名（Wei-Ying Ma / Jean-Luc）：每一段都是首字母大写的普通词。模型名
    （BERT-base / GPT-2 / ViT-B / BigBird-ITC）都带着非 Title case 的段，不会被当成人名。"""
    parts = entity.strip(".").split("-")
    return len(parts) > 1 and all(re.fullmatch(r"[A-Z][a-z]+", p) for p in parts)


def _caps_heading_compound(src: str, entity: str) -> bool:
    """全大写标题里的连字符复合词（PIXEL-SPACE VIDEO DIFFUSION / CAMERA-CONDITIONED）：标题整体
    大写，复合词的每段都是普通词的纯大写形式，译文写成汉字是正常的。"""
    parts = entity.strip(".").split("-")
    if len(parts) < 2 or not all(re.fullmatch(r"[A-Z]{2,}", p) for p in parts):
        return False
    i = src.find(entity)
    if i < 0:
        return False
    a = src.rfind("\n", 0, i) + 1
    b = src.find("\n", i)
    words = re.findall(r"[A-Za-z]{2,}", src[a:b if b >= 0 else len(src)])
    return len(words) >= 3 and sum(w.isupper() for w in words) >= 0.8 * len(words)


# 「多词专名, 缩写」：缩写是前面名称的别称（University at Buffalo, SUNY / … Institute of Technology, MIT）。
# 要么三个词以上，要么带 of / at / the 这类只出现在名称内部的连接词。and / for / in / on 不能当连接词：
# 「SuperGLUE, RTE and the Stanford Question Answering Dataset, SQuAD」里的 RTE 是列表的下一项，
# 「In NLP, BERT」「Using BERT, ELECTRA」前面只是一个大写的普通词加一个名字，都不算别称。
_NAME_WORD = r"[A-Z][A-Za-z0-9]*(?:\s+(?:of|at|the|de|du))*"
_NAME_CONN = r"[A-Z][A-Za-z0-9]*\s+(?:of|at|the|de|du)"
_ALIAS_ABBREV = re.compile(
    rf"\b(?:(?:{_NAME_WORD}\s+){{2,4}}{_NAME_WORD}|(?:{_NAME_CONN}\s+)+{_NAME_WORD}),"
    rf"\s*([A-Z]{{2,}}[A-Za-z0-9]*)\b")


def _alias_words(src: str) -> set[str]:
    """「多词专名, 别称缩写」整对里的专名词和缩写：名称译成中文时别称一并译出
    （University at Buffalo, SUNY → 纽约州立大学布法罗分校），都不算丢失。只认紧跟在多词专名
    后面的那一个；列表里的下一个（T5, BERT / SuperGLUE, RTE）前面只有一个词，照查。"""
    out: set[str] = set()
    for m in _ALIAS_ABBREV.finditer(src):
        out.update(re.findall(r"\b[A-Z][A-Za-z0-9]*\b", m.group(0)))
    return out


def _entity_kept(entity: str, src: str, dst: str, dst_nums: set[str]) -> bool:
    """实体在译文里算保留：原样 / 不分大小写在场；复数变单数（GPUs → GPU）；缩写的中文译法；
    月份写成数字；复合名的每一部分要么在译文里、要么是普通词（Transformer-based → 基于
    Transformer）；源文别处出现过它的小写形式（普通词被大写了）。"""
    e = entity.strip(".")
    key = e.lower()
    dst_low = dst.lower()
    if e and (e in dst or key in dst_low):
        return True
    if key.endswith("s") and key[:-1] in dst_low:
        return True
    if ".pdf" in key or ".com" in key:
        return True      # 文件名 / 域名残骸
    if _SCALE_LETTER_RE.fullmatch(e) and _expand_scales(e) in dst_nums:
        return True      # 110M → 1.1 亿
    ys = re.fullmatch(r"(\d{4})([a-z])", e)
    if ys and ys.group(1) in dst_nums:
        return True      # 参考文献里同作者同年的年份后缀（2026b → 2026 年 b）
    if any(zh in dst_low for zh in _ENTITY_ZH_EQUIV.get(key, ())):
        return True
    mon = _MONTH_NUM.get(key)
    if mon and (mon in dst_nums or f"{mon}月" in dst or f"{mon} 月" in dst
                or f"{_MONTH_ZH[int(mon) - 1]}月" in dst):
        return True
    parts = [p for p in e.split("-") if p]
    # 全大写段组成的复合词（PIXEL-SPACE）在正文里是专名，不走「每段都是普通词」这条
    caps_only = len(parts) > 1 and all(re.fullmatch(r"[A-Z]{2,}", p) for p in parts)
    if not caps_only and len(parts) > 1 and all(
            p.lower() in dst_low or p.lower() in _ENTITY_COMMON_WORDS or _pdf_glued(p)
            or (len(p) < 2 and re.search(rf"(?<![A-Za-z]){re.escape(p)}(?![A-Za-z])", dst))
            for p in parts):
        return True
    if key in _ENTITY_COMMON_WORDS or _pdf_glued(e):
        return True
    n_any = len(re.findall(rf"\b{re.escape(key)}\b", src.lower()))
    n_cap = len(re.findall(rf"\b{re.escape(entity)}\b", src))
    return n_any > n_cap


# ---- 数字等价写法（修复二轮）：英文数词、中文数字、上下标、PDF 拆开的数位 ----

_EN_NUM_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
                 "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
                 "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
                 "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "dozen": 12}
_EN_NUM_SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9,
                  "trillion": 10 ** 12}
_EN_NUM_IRREG = {"first": 1, "second": 2, "third": 3, "fifth": 5, "eighth": 8, "ninth": 9, "twelfth": 12}
_ZH_DIG = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9}
_ZH_UNIT = {"十": 10, "百": 100, "千": 1000}
_ZH_BIG = {"万": 10 ** 4, "亿": 10 ** 8}
_ZH_NUM_RE = re.compile(r"[零〇一二两三四五六七八九十百千万亿]+")
# 带小数点的写法（三点五 / 十点二五）要整体取，否则会被拆成 3 和 5 两个数
_ZH_NUM_ANY = re.compile(r"[零〇一二两三四五六七八九十]+点[零〇一二三四五六七八九]+"
                         r"|[零〇一二两三四五六七八九十百千万亿]+")


def _en_num_value(word: str) -> int | None:
    t = word.lower()
    if t in _EN_NUM_WORDS:
        return _EN_NUM_WORDS[t]
    if t in _EN_NUM_IRREG:
        return _EN_NUM_IRREG[t]
    if t in _EN_NUM_SCALES:
        return _EN_NUM_SCALES[t]
    for suf in ("ieth", "th", "st", "nd", "rd"):
        if t.endswith(suf):
            base = t[:-len(suf)] + ("y" if suf == "ieth" else "")
            if base in _EN_NUM_WORDS:
                return _EN_NUM_WORDS[base]
    return None


def _en_num_phrase(run: list[int | None]) -> list[str]:
    """eight → 8；forty third → 43；one hundred twenty → 120。多词按英文进位累加。"""
    vals = [v for v in run if v is not None]
    if len(vals) == 1:
        return [str(vals[0])]
    total = section = cur = 0
    for v in vals:
        if v == 100:
            cur = (cur or 1) * 100
        elif v >= 1000:
            section = ((section + cur) or 1) * v
            total += section
            section = cur = 0
        else:
            cur += v
    return [str(total + section + cur)]


def _soft_numbers(text: str) -> list[str]:
    """文字写法的数（英文数词、中文数字）→ 阿拉伯数字串。只用来抵消数字比对里的差，
    不单独产生警告：写法等价不是丢失，而「一个 / 一些」这类高频字也不该把真丢的数字抵掉太多。"""
    out: list[str] = []
    s = str(text or "")
    run: list[int | None] = []
    for m in re.finditer(r"[A-Za-z]+", s):
        v = _en_num_value(m.group(0))
        if v is not None:
            run.append(v)
        elif m.group(0).lower() == "and" and run:
            run.append(None)
        else:
            if run:
                out += _en_num_phrase(run)
            run = []
    if run:
        out += _en_num_phrase(run)
    out += [v for m in re.finditer(r"[A-Za-z]+", s) if (v := _MONTH_NUM.get(m.group(0).lower()))]
    for m in _ZH_NUM_ANY.finditer(s):
        head, _, tail = m.group(0).partition("点")
        if tail:
            # 小数：整数部分按进位算，小数部分逐位读（三点五 = 3.5、十点二五 = 10.25）
            v = _zh_num_value(head)
            if v is not None:
                out.append(f"{v}." + "".join(str(_ZH_DIG[ch]) for ch in tail))
            continue
        v = _zh_num_value(m.group(0))
        if v is not None:
            # 百分之五十 = 50%
            pct = s[max(0, m.start() - 3):m.start()] == "百分之"
            out.append(f"{v}%" if pct else str(v))
    return out


def _zh_num_value(s: str) -> int | None:
    if all(ch in _ZH_DIG for ch in s):
        # 纯数字串：「两个」= 2 算；「一」太常见（一个 / 进一步 / 统一），单独出现不算；
        # 「两三个」「四五个」是约数不算；三位及以上是逐位读法（二零一五 = 2015、一零二四 = 1024）
        if len(s) == 1:
            return None if s == "一" else _ZH_DIG[s]
        if len(s) == 2:
            return None
        return int("".join(str(_ZH_DIG[ch]) for ch in s))
    total = section = digit = 0
    for ch in s:
        if ch in _ZH_DIG:
            digit = _ZH_DIG[ch]
        elif ch in _ZH_UNIT:
            section += (digit or 1) * _ZH_UNIT[ch]
            digit = 0
        elif ch in _ZH_BIG:
            total = (total + section + digit) * _ZH_BIG[ch]
            section = digit = 0
    return total + section + digit


def _join_digits(target: str, pool: Counter) -> list[str] | None:
    """target 能否由 pool 里剩下的数按顺序拼出来（'524288' ← 5, 2, 4, 2, 8, 8），至少两段；
    拆开的数位里最多一个带百分号，带百分号时拼出来的是目标的百分数写法
    （'1 0 \\%' → 1、0% 拼成 10%，即 0.1）。返回用到的数，拼不出返回 None。"""
    variants = [target]
    try:
        alt = format((Decimal(target) * 100).normalize(), "f")
    except ArithmeticError:
        alt = target
    if alt != target and re.fullmatch(r"\d+(?:\.\d+)?", alt):
        variants.append(alt)
    steps = [0]

    def _rec(v: str, i: int, used: list[str], pct_left: int) -> list[str] | None:
        steps[0] += 1
        if steps[0] > 20000:
            return None
        if i == len(v):
            n_pct = 1 - pct_left
            if len(used) < 2 or n_pct > 1 or (v != target and n_pct != 1):
                return None
            joined = "".join(k.rstrip("%") for k in used)
            return used if _same_qty(joined + ("%" if n_pct else ""), target) else None
        for k in sorted(pool, key=len, reverse=True):
            body = k.rstrip("%")
            if (pool[k] <= 0 or not re.fullmatch(r"\d+(?:\.\d+)?", body)
                    or (k.endswith("%") and pct_left <= 0) or not v.startswith(body, i)):
                continue
            pool[k] -= 1
            r = _rec(v, i + len(body), used + [k], pct_left - int(k.endswith("%")))
            pool[k] += 1
            if r is not None:
                return r
        return None

    for v in variants:
        found = _rec(v, 0, [], 1)
        if found is not None:
            return found
    return None


def _reconcile_split_digits(missing: Counter, extra: Counter) -> None:
    """PDF 常把一个数的数位拆开（'about1 0 \\%' = 10%、'2 ^ { 1 9 } = 5 2 4 { , } 2 8 8' 里的
    524288）：译新增的数能由源缺失的几个数按顺序拼出来 → 互相抵消。同一个数出现几次就拼几次。"""
    for e in sorted(extra, key=len, reverse=True):
        target = e.rstrip("%")
        while extra.get(e) and len(target) >= 2 and (found := _join_digits(target, missing)):
            for k in found:
                missing[k] -= 1
            extra[e] -= 1


# PDF 把公式里的数拆成单个数位：'3 0 7 2' = 3072、'0 . 9 8' = 0.98、'2 ^ { 3 5 }'、'2 , 0 4 8'。
# 只在文本里有 LaTeX 残骸 / 公式占位符时拼——普通正文里相邻的两个数（「3 个 5 维」）不能拼。
_MATH_MARK = re.compile(r"\\[a-zA-Z]+|[_^]\s*\{|⟨")
_SPACED_DEC = re.compile(r"(?<=\d)\s+\.\s+(?=\d)")
_SPACED_DIGITS = re.compile(r"\d(?:\s+\d)+")
# 型号名里的数字（GPT-3 / T5 / P100 / ConvS2S）和维度后缀（2D）不是独立的数：译文把重复的
# 「GPT-3」写成「该模型」不算丢数字。全大写 / 单字母 / 驼峰打头的才是型号名，「Figure2」是
# PDF 把词和数字粘在一起，照常算数。只在两侧都出现同一个型号名时才排除——目录页码粘连
# （'3.8NLI20' 对 '3.8 NLI20'）只有一侧能匹配，排除反而制造不对称。
# DOI / arXiv 号 / URL / 邮箱 / ISSN 是标识符：只把断行接回去再参与比对（被改了要能查出来）。
_NAME_NUM = re.compile(r"\b(?:[A-Z]{1,6}|[A-Z][a-z]+[A-Z][A-Za-z]{1,8})-?\d+[A-Za-z]{0,4}\b")
# 维度后缀（1D convolution → 一维卷积）无条件排除
_DIM_SUFFIX = re.compile(r"\b\d+\s?[-–]\s?[Dd]\b|\b\d+[Dd]\b")
# PDF 常在行尾把 URL / DOI 拆成两段（'…/file/⏎39235c56…-Conference.pdf'）：后面允许接一段
# 8 字符以上的续尾；arXiv 号、URL 的冒号后可能正好换行。
_ID_TAIL = r"(?:\s+[A-Za-z0-9_/.\-%?#=&+~:-]{8,})?"
_ID_SPAN = re.compile(
    r"\b10\.\s*\d{4,}\s*/\s*[^\s，。；）]+" + _ID_TAIL
    + r"|https?:\s*//[^\s，。；）]+" + _ID_TAIL
    + r"|arxiv:\s*\d{4}\.\s*\d{4,5}(?:v\d+)?"
    + r"|\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b|ISSN\s*\d{4}-[\dXx]{4}", re.IGNORECASE)


def _join_spaced_digits(text: str, raw: str) -> None:
    """就地改写：text 是清过残骸的文本，有没有残骸要看清之前的 raw。"""
    if not _MATH_MARK.search(raw):
        return None
    return _SPACED_DIGITS.sub(lambda m: re.sub(r"\s+", "", m.group(0)), _SPACED_DEC.sub(".", text))


# 量级词：110 million / 110M / 1.1 亿 / 25000 万 都写成 110000000 再比。单词量级可带空格，
# 单字母量级（k / M / B）必须紧贴数字——「Layer 12 K」里的 K 不是量级。中文复合量级
# （1 万亿 / 3 千万）整体取，不能拆成「1 万」；表里没有的组合（千百）原样留着。
_SCALE_WORDS = {"hundred": 2, "thousand": 3, "million": 6, "billion": 9, "trillion": 12,
                "k": 3, "m": 6, "b": 9, "百": 2, "千": 3, "万": 4, "亿": 8,
                "百万": 6, "千万": 7, "万亿": 12}
_SCALE_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(hundred|thousand|million|billion|trillion)s?(?![A-Za-z])"
    r"|(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*([百千万亿]+)")
_DETACHED_PCT = re.compile(r"(?<=\d)\s+%")
_SCALE_LETTER_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)([kKMB])(?![A-Za-z0-9])")


_SCALE_LETTER_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)([kKMB])(?![A-Za-z0-9])")
# '3 4 \mathrm { B }tokens' = 34B tokens：清残骸之前先把 \mathrm{B} 贴到数字上（数位一起拼上，
# 后面补一个占位符——量级后面可能紧跟着词，不然字母量级的右边界不成立）。
_MATHRM_UNIT = re.compile(r"((?:\d\s*)+)(?<=\d)\s*\\mathrm\s*\{\s*([KMBkmb])\s*\}")
# '8 5 . 0 \mathrm { F } 1' = 85.0 F1：\mathrm{F} 和后面的数字贴回一个词
_MATHRM_NAME = re.compile(r"\\mathrm\s*\{\s*([A-Za-z]{1,4})\s*\}\s*(?=\d)")


def _expand_scales(text: str) -> str:
    def _sub(m: re.Match) -> str:
        num = m.group(1) or m.group(3)
        unit = m.group(2) or m.group(4)
        if unit.lower() not in _SCALE_WORDS:
            return m.group(0)
        val = format((Decimal(num) * Decimal(10) ** _SCALE_WORDS[unit.lower()]).normalize(), "f")
        return val if "." not in val else val.rstrip("0").rstrip(".")
    return _SCALE_WORD_RE.sub(_sub, _SCALE_LETTER_RE.sub(_sub, text))


def _same_qty(a: str, b: str) -> bool:
    """两个数字串是不是同一个量：相等，或差一个百分号（10% = 0.1）。"""
    try:
        fa, fb = float(a.rstrip("%")), float(b.rstrip("%"))
    except ValueError:
        return False
    if abs(fa - fb) < 1e-9:
        return True
    return bool(a.endswith("%") and abs(fa / 100 - fb) < 1e-12
                or b.endswith("%") and abs(fb / 100 - fa) < 1e-12)


_TIME_UNIT_EN = {"second": 1, "seconds": 1, "sec": 1, "minute": 60, "minutes": 60, "min": 60,
                 "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600, "day": 86400, "days": 86400,
                 "week": 604800, "weeks": 604800}
_TIME_UNIT_ZH = {"秒": 1, "分钟": 60, "分": 60, "小时": 3600, "钟头": 3600, "天": 86400, "日": 86400,
                 "周": 604800, "星期": 604800}
_TIME_EN_RE = re.compile(
    r"\b([A-Za-z]+|\d+(?:\.\d+)?)\s*(second|seconds|sec|minute|minutes|min|hour|hours|hr|hrs"
    r"|day|days|week|weeks)\b", re.IGNORECASE)
_TIME_ZH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(秒|分钟|钟头|小时|星期|天|日|周|分)")


def _time_quantities(text: str) -> dict[str, float]:
    """带时间单位的数 → 秒数：'twelve hours' 和 '12 小时' 都是 {'12': 43200.0}。"""
    out: dict[str, float] = {}
    for m in _TIME_EN_RE.finditer(text):
        tok = m.group(1)
        v = float(tok) if tok[0].isdigit() else _en_num_value(tok)
        if v is not None:
            out.setdefault(tok if tok[0].isdigit() else str(v), v * _TIME_UNIT_EN[m.group(2).lower()])
    for m in _TIME_ZH_RE.finditer(text):
        out.setdefault(m.group(1), float(m.group(1)) * _TIME_UNIT_ZH[m.group(2)])
    return out


def _reconcile_units(missing: Counter, extra: Counter, soft_s: list[str],
                     qty_s: dict[str, float], qty_d: dict[str, float]) -> None:
    """时间单位换算（twelve hours → 0.5 天）：同一个量只是写法不同，互相抵消。"""
    for x, qx in qty_d.items():
        if not extra.get(x):
            continue
        for y, qy in qty_s.items():
            if abs(qx - qy) > 1e-9:
                continue
            if missing.get(y):
                missing[y] -= 1
            elif y not in soft_s:
                continue
            extra[x] -= 1
            break


# 化学式 → 中文读法：PDF 里下标常和符号拆开（「O 2」「O _ { 2 }」），译成「氧气」或写成「O₂」
# 不算丢数字（下标数字「₂」不在 _SUP_DIGITS 里，数字计数认不出它）。只认这几种常见式子；
# 译文里写成 ASCII 数字的式子本来就对得上，不重复抵消；其余至多抵消译文里名称 /「₂」出现的次数。
_FORMULA_SEP = r"[\s{}_]*"
_FORMULA_DIGIT = "[2₂]"
_FORMULA_RE = re.compile(
    rf"(?<![A-Za-z])(?:H{_FORMULA_SEP}{_FORMULA_DIGIT}{_FORMULA_SEP}O{_FORMULA_SEP}{_FORMULA_DIGIT}"
    rf"|C{_FORMULA_SEP}O{_FORMULA_SEP}{_FORMULA_DIGIT}|N{_FORMULA_SEP}{_FORMULA_DIGIT}"
    rf"|O{_FORMULA_SEP}{_FORMULA_DIGIT})(?![A-Za-z0-9₂])")
_FORMULA_NAMES = {"H2O2": ("过氧化氢", "双氧水"), "CO2": ("二氧化碳",), "N2": ("氮气",), "O2": ("氧气",)}


def _formula_keys(text: str) -> tuple[Counter, Counter]:
    """→ (各化学式出现的次数, 其中下标写成「₂」的次数)。"""
    keys, subs = Counter(), Counter()
    for m in _FORMULA_RE.finditer(text):
        key = re.sub(r"[\s{}_]+", "", m.group(0))
        keys[key.replace("₂", "2")] += 1
        subs[key.replace("₂", "2")] += "₂" in key
    return keys, subs


def _reconcile_formulas(missing: Counter, s_n: str, d_n: str) -> None:
    """源里的化学式在译文里写成了名称或下标数字（O 2 → 氧气 / O₂）：它的下标数字不算丢。"""
    fs, _ = _formula_keys(s_n)
    fd, fd_sub = _formula_keys(d_n)
    for key, n_s in fs.items():
        n_name = sum(d_n.count(name) for name in _FORMULA_NAMES.get(key, ()))
        cancel = max(0, min(n_s - (fd.get(key, 0) - fd_sub.get(key, 0)), fd_sub.get(key, 0) + n_name))
        for digit in re.findall(r"\d", key):
            if missing.get(digit):
                missing[digit] -= min(cancel, missing[digit])


_SEV_HIGH, _SEV_MED = "high", "medium"


def check_fidelity(src: str, dst: str, terms: list[dict] | None = None) -> dict:
    """译文保真检查（V9 步骤 1）：数字多重集 / 否定出现性 / 实体集合 / 引用计数 /
    术语覆盖 → {warnings:[{code,detail,severity}], fidelity_ok}。

    fidelity_ok = 无 high 级警告（数字丢失/实体丢失/否定丢失）；**不阻断交付**
    （format_ok 仍只管占位符），警告落 fidelity_json 供阅读器「待核对」标注。

    修复二轮（写法等价不算丢失，方向两侧对称）：
    - 数字：计数前先预处理——引用标记（⟦⟧ 按原始内容判，公式占位符不算）、LaTeX 残骸换成占位符、
      PDF 拆开的数位拼回去、分离的百分号贴回、断行的标识符接回去、两侧都出现的型号名里的数字和
      维度后缀不算数；再按量级词展开（110 million / 110M / 1.1 亿）、时间单位换算（twelve hours →
      0.5 天）、差一个百分号（10% = 0.1）、化学式写成名称（O 2 → 氧气）、英文数词与中文数字
      （含逐位读法、小数、百分之）抵消。
    - 专名：普通英文词的大写不算专名，缩写按中文译法算保留；名单块、标题里的大写词、名称后的别称
      缩写随名称一起译出；全大写标题里的复合词是普通词。
    - 否定：出现性之外再比含否定的句子数（译文少一句 → medium 的 negation_drop）。"""
    warnings: list[dict] = []
    s, d = str(src or ""), str(dst or "")
    s_n = s.replace("\\%", "%").translate(_SUP_DIGITS)
    d_n = d.replace("\\%", "%").translate(_SUP_DIGITS)

    def _count(txt: str, other: str) -> Counter:
        t = _MATHRM_NAME.sub(r"\1", txt)
        t = _DIM_SUFFIX.sub(
            " ", _MATHRM_UNIT.sub(lambda m: re.sub(r"\s+", "", m.group(1)) + m.group(2) + "¤", t))
        t = _DETACHED_PCT.sub("%", _strip_cites(t))
        t = _ID_SPAN.sub(lambda m: re.sub(r"\s+", "", m.group(0)), t)
        # 比到数字为止（'F1in' 是 PDF 把 F1 和后面的词粘在一起）
        common = {re.match(r"[^\d]*\d+", w).group(0).lower() for w in _NAME_NUM.findall(txt)}
        common &= {re.match(r"[^\d]*\d+", w).group(0).lower() for w in _NAME_NUM.findall(other)}
        if common:
            t = _NAME_NUM.sub(
                lambda m: " " if re.match(r"[^\d]*\d+", m.group(0)).group(0).lower() in common
                else m.group(0), t)
        if (joined := _join_spaced_digits(t, txt)) is not None:
            t = joined
        t = re.sub(r"(?<=\d),(?=\d)", "", t)
        t = t.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
        return Counter(_NUM.findall(_expand_scales(t)))

    sn, dn = _count(s_n, d_n), _count(d_n, s_n)
    missing, extra = sn - dn, dn - sn
    _reconcile_formulas(missing, s_n, d_n)      # 先于数词抵消：式子的下标归式子
    for v in _soft_numbers(d_n):          # 译文里的「十二 / 两个」抵掉源的 12 / 2
        if missing.get(v):
            missing[v] -= 1
    soft_s = _soft_numbers(s_n)
    for v in soft_s:                       # 源文的 twelve / Forty-third 抵掉译文的 12 / 43
        for k in (v, v + "%"):
            if extra.get(k):
                extra[k] -= 1
                break
    _reconcile_split_digits(missing, extra)
    _reconcile_units(missing, extra, soft_s, _time_quantities(s_n), _time_quantities(d_n))
    for x in list(extra):                  # 10% → 0.1：差一个百分号的两个数是同一个量
        for y in list(missing):
            if extra[x] and missing[y] and _same_qty(y, x):
                missing[y] -= 1
                extra[x] -= 1
    for num, n in sorted(missing.items()):
        if n > 0:
            warnings.append({"code": "number_missing", "detail": f"{num}（源出现 {sn[num]} 次）",
                             "severity": _SEV_HIGH})
    for num, n in sorted(extra.items()):
        if n > 0:
            warnings.append({"code": "number_extra", "detail": f"{num}（译新增 {n} 次）",
                             "severity": _SEV_MED})
    # F3：否定按出现性（两侧各自同时用中英两套标记；中文掩非否定词）
    neg_src, neg_dst = _has_negation(s), _has_negation(d)
    if neg_src and not neg_dst:
        warnings.append({"code": "negation_drop", "detail": "源有否定 / 译无否定",
                         "severity": _SEV_HIGH})
    elif neg_dst and not neg_src:
        warnings.append({"code": "negation_extra", "detail": "译有否定 / 源无否定",
                         "severity": _SEV_MED})
    elif neg_src and neg_dst:
        # 译文里一句弱否定（无关 / 缺乏）可能对应源文的一句核心否定（not correlate / lack）→ 容一句
        n_src, n_dst = _neg_sentence_count(s), _neg_sentence_count(d)
        if n_src > n_dst + int(_has_weak_negation(d)):
            warnings.append({"code": "negation_drop",
                             "detail": f"含否定的句子 源{n_src} / 译{n_dst}", "severity": _SEV_MED})
    strong_s, plain_s = _entities(s)
    strong_d, plain_d = _entities(d)
    dst_nums = set(dn) | set(_soft_numbers(d_n))
    # 名单类块（作者 / 单位 / 参考文献）：首字母大写的词几乎全是人名地名，译文写成汉字是正常的。
    # 只放过这一类（Title case）；全大写缩写（CVPR / LIVE）照查。标题这类短块（没有句末标点）
    # 同理：每个词都首字母大写，大写不等于专名。
    caps_s = set(_ENTITY_ALLCAP.findall(s))
    title_s = plain_s - caps_s
    n_words = len(re.findall(r"[A-Za-z]+", s))
    name_list = len(title_s) >= 5 and len(title_s) > 0.15 * max(1, n_words)
    # 「3.2 Attention」里数字后面的小数点不算句末标点
    heading = n_words <= 15 and not re.search(r"(?<=[^\s\d])[.!?。！？](?:\s|$)", s)
    alias_s = _alias_words(s)
    for e in sorted(strong_s - strong_d):
        if name_list and _hyphen_name(e):      # 名单里的连字符人名（Wei-Ying）随整份名单译成汉字
            continue
        if _caps_heading_compound(s, e):
            continue
        if _entity_kept(e, s, d, dst_nums):
            continue
        parts = [p for p in e.strip(".").split("-") if p]
        strong = len(parts) > 1 and all(_name_like(p) for p in parts)
        warnings.append({"code": "entity_missing", "detail": e,
                         "severity": _SEV_HIGH if strong or len(parts) == 1 else _SEV_MED})
    for e in sorted((plain_s - plain_d) - strong_s - alias_s
                    - (title_s if name_list or heading else set())):
        if _entity_kept(e, s, d, dst_nums):
            continue
        warnings.append({"code": "entity_missing", "detail": e,
                         "severity": _SEV_MED})
    keys_s, keys_d = _cite_keys(s), _cite_keys(d)
    if keys_s != keys_d:
        lost = sorted((keys_s - keys_d).elements())
        added = sorted((keys_d - keys_s).elements())
        warnings.append({"code": "citation_count",
                         "detail": f"引用键 源{sum(keys_s.values())} / 译{sum(keys_d.values())}"
                                   f"（译缺 {lost[:5]}，译多 {added[:5]}）",
                         "severity": _SEV_MED})
    for t in terms or []:
        term, tr = str(t.get("term") or ""), str(t.get("translation") or "")
        if term and tr and _term_pattern(term).search(s) and tr not in d:
            warnings.append({"code": "term_missing", "detail": f"{term} → {tr}",
                             "severity": _SEV_MED})
    return {"warnings": warnings,
            "fidelity_ok": not any(w["severity"] == _SEV_HIGH for w in warnings)}


# ---------- 句级对齐（V9 步骤 2）：带字符区间的动态规划对齐 ----------
# 旧实现按序号贪心 1:1：译文拆句 / 并句 / 调序之后整段错位。这里做序列对齐——
# 代价 = 长度比偏离（按整块的中英长度比例归一）+ 并组惩罚 + 锚点词未覆盖；
# 允许 1↔2 / 2↔1 并组与单边留空，由代价决定，不强行 1:1 也不强行并组。
_ABBREV_MASK = [
    (re.compile(r"\b(?:e\.g|i\.e|et al|Fig|Figs|Tab|vs|cf|Eq|Eqs|Sec|Ref|Nos|No|ca|w\.r\.t|resp|approx)\.",
                re.IGNORECASE), lambda m: m.group(0)[:-1] + "§"),
    (re.compile(r"\b([A-Z])\.\s(?=[A-Z][a-z])"), lambda m: m.group(1) + "§ "),
]
_SENT_SPLIT_LATIN = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'\[])")
_SENT_SPLIT_CJK = re.compile(r"(?<=[。！？])")
_MATH_SPAN_RE = re.compile(
    r"(?<!\\)\$\$.+?(?<!\\)\$\$"
    r"|(?<!\\)\$(?![\s$])(?:\\[^\n]|[^$\n\\])*?(?<![\s\\])\$(?!\d)",
    re.DOTALL)
# 单 $ 行内公式按 Pandoc 规则：\$ 转义；开 $ 后紧跟非空白；闭 $ 前紧跟非空白且其后不能紧跟数字
# （$5 … $10 这种货币写法因此不会跨句配对）；$$…$$ 跨行展示公式保持原规则。
# 锚点词：译文里通常原样保留的 token——引用标记、数字、全大写缩写/型号、arXiv/DOI 标识。
# 普通大写词（会议名、人名首字母）会被翻译，不能当锚点（金标实测：把 Eleventh /
# International 当锚点会让参考文献块整句判成留空）
_ANCHOR_RE = re.compile(
    r"\[\d+(?:[,\s–\-]+\d+)*\]"
    r"|\b\d+(?:\.\d+)?%?\b"
    r"|\b[A-Z]{2,}[A-Za-z0-9-]*\b"
    r"|\b[A-Z]+\d+[A-Za-z0-9-]*\b"
    r"|arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?"
    r"|\b10\.\d{4,9}/\S+")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-'’][A-Za-z0-9]+)*")
_ALIGN_SKIP_COST = 0.75          # 单边留空的代价（并组代价高于它 = 没证据不硬并）
_ALIGN_GROUP_PEN = 0.70          # 每多并一句的惩罚
_ALIGN_ANCHOR_W = 0.60           # 源句锚点词在译句里没出现的惩罚权重
_ALIGN_TIE = 0.004               # 留空的破平项：等代价时把留空留给靠后的句（从头对齐）


def _text_weight(text: str) -> float:
    """跨语言的「内容量」度量：中文字数 + 拉丁词数 × 1.7（100 英文词 ≈ 170 汉字）。

    按字符数比长度在中英之间不可比，且会被原样保留的人名/网址带偏（参考文献块）；
    按内容量比，英译中、中译英、混排都落在 1 附近。"""
    return len(_CJK_RE.findall(text)) + 1.7 * len(_LATIN_WORD_RE.findall(text))


def _split_sentences_spans(text: str) -> list[tuple[int, int]]:
    """句级切分并保留在原文里的字符区间（逐字子串，阅读器高亮直接用）。

    拉丁文：句末标点 + 空白 + 大写/引号/括号开头，常见缩写先等长遮蔽（偏移不变）；
    中文：句末标点之后。"""
    text = str(text or "")
    if not text.strip():
        return []
    masked = text
    if detect_lang(text) != "zh":
        for rx_m, rep in _ABBREV_MASK:
            masked = rx_m.sub(rep, masked)
        rx = _SENT_SPLIT_LATIN
    else:
        rx = _SENT_SPLIT_CJK
    # 公式内部等长遮蔽（§ 替换非 $ 字符，长度严格不变）：分句点永不落在 $...$ 里，
    # 后面仍按 m.start()/m.end() 在原 text 上切，src_span/dst_span 保持逐字切片。
    def _mask_math(m: re.Match) -> str:
        g = m.group(0)
        return "$$" + "§" * (len(g) - 4) + "$$" if g.startswith("$$") else "$" + "§" * (len(g) - 2) + "$"

    masked = _MATH_SPAN_RE.sub(_mask_math, masked)
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in rx.finditer(masked):
        seg = text[pos:m.start()]
        if seg.strip():
            spans.append((pos + (len(seg) - len(seg.lstrip())), pos + len(seg.rstrip())))
        pos = m.end()
    tail = text[pos:]
    if tail.strip():
        spans.append((pos + (len(tail) - len(tail.lstrip())), pos + len(tail.rstrip())))
    return spans


def _anchors_of(text: str) -> set[str]:
    return {a.lower() for a in _ANCHOR_RE.findall(text)}


def align_sentences(src: str, dst: str) -> dict:
    """句级对齐（V9 步骤 2）：序列对齐，不强行 1:1。

    pairs = [{src, dst, confidence, src_span, dst_span, n_src, n_dst}]——src/dst 是
    原文/译文的逐字子串，*_span 是它在原文里的 [起, 止) 字符区间（阅读器悬停联动直接
    用）；并组对（1↔2 / 2↔1）的区间覆盖整组。单边留空的句落 unmatched_src/unmatched_dst
    （文本）与 unmatched_*_spans（区间）。"""
    sa, sb = _split_sentences_spans(src), _split_sentences_spans(dst)
    src, dst = str(src or ""), str(dst or "")
    na, nb = len(sa), len(sb)
    out: dict = {"pairs": [], "unmatched_src": [], "unmatched_dst": [],
                 "unmatched_src_spans": [], "unmatched_dst_spans": [],
                 "n_src": na, "n_dst": nb, "method": "dp"}
    if not na or not nb:
        out["unmatched_src"] = [src[s:e] for s, e in sa]
        out["unmatched_src_spans"] = [[s, e] for s, e in sa]
        out["unmatched_dst"] = [dst[s:e] for s, e in sb]
        out["unmatched_dst_spans"] = [[s, e] for s, e in sb]
        return out
    la = [max(1.0, _text_weight(src[s:e])) for s, e in sa]
    lb = [max(1.0, _text_weight(dst[s:e])) for s, e in sb]
    # 不按整块比例再归一：短块里一句漏译就会把整块比例带偏，让正常的一一对应反而显得
    # 偏离、并组显得更划算。内容量度量本身在中英之间已落在 1 附近。
    scale = 1.0
    anchors_a = [_anchors_of(src[s:e]) for s, e in sa]

    def cost(i: int, k: int, j: int, l: int) -> tuple[float, float]:
        """并 sa[i:i+k] ↔ sb[j:j+l] 的 (总代价, 长度偏离 d)。"""
        a = sum(la[i:i + k])
        b = sum(lb[j:j + l])
        ratio = b / max(1.0, a * scale)
        d = abs(math.log(ratio)) if ratio > 0 else 6.0
        anc: set[str] = set()
        for t in range(i, i + k):
            anc |= anchors_a[t]
        miss = (1.0 - len(anc & _anchors_of(dst[sb[j][0]:sb[j + l - 1][1]])) / len(anc)) if anc else 0.0
        return (d + _ALIGN_GROUP_PEN * ((k - 1) + (l - 1)) + _ALIGN_ANCHOR_W * miss, d)

    inf = float("inf")
    best = [[inf] * (nb + 1) for _ in range(na + 1)]
    back: list[list] = [[None] * (nb + 1) for _ in range(na + 1)]
    best[0][0] = 0.0
    for i in range(na + 1):
        for j in range(nb + 1):
            cur = best[i][j]
            if cur == inf:
                continue
            if i < na and cur + _ALIGN_SKIP_COST + _ALIGN_TIE * (na - i) / na < best[i + 1][j]:
                best[i + 1][j] = cur + _ALIGN_SKIP_COST + _ALIGN_TIE * (na - i) / na
                back[i + 1][j] = (i, j, 1, 0)
            if j < nb and cur + _ALIGN_SKIP_COST + _ALIGN_TIE * (nb - j) / nb < best[i][j + 1]:
                best[i][j + 1] = cur + _ALIGN_SKIP_COST + _ALIGN_TIE * (nb - j) / nb
                back[i][j + 1] = (i, j, 0, 1)
            for k in (1, 2):
                if i + k > na:
                    break
                for l in (1, 2):
                    if j + l > nb:
                        break
                    c, _ = cost(i, k, j, l)
                    if cur + c < best[i + k][j + l]:
                        best[i + k][j + l], back[i + k][j + l] = cur + c, (i, j, k, l)
    steps = []
    i, j = na, nb
    while i or j:
        pi, pj, k, l = back[i][j]
        steps.append((pi, pj, k, l))
        i, j = pi, pj
    for i, j, k, l in reversed(steps):
        if k and l:
            c, d = cost(i, k, j, l)
            conf = math.exp(-d) * (1.0 if k == l else 0.85)
            out["pairs"].append({"src": src[sa[i][0]:sa[i + k - 1][1]],
                                 "dst": dst[sb[j][0]:sb[j + l - 1][1]],
                                 "confidence": round(min(1.0, conf), 2),
                                 "src_span": [sa[i][0], sa[i + k - 1][1]],
                                 "dst_span": [sb[j][0], sb[j + l - 1][1]],
                                 "n_src": k, "n_dst": l})
        elif k:
            out["unmatched_src"].append(src[sa[i][0]:sa[i][1]])
            out["unmatched_src_spans"].append([sa[i][0], sa[i][1]])
        else:
            out["unmatched_dst"].append(dst[sb[j][0]:sb[j][1]])
            out["unmatched_dst_spans"].append([sb[j][0], sb[j][1]])
    return out


def check_term_consistency(paper_id: str, lang: str = "zh") -> dict:
    """术语一致性扫描（V9 步骤 3）：该论文全部译文中，术语表命中的源术语是否
    按译法出现。报覆盖率与缺失清单（缺术语 ≠ 错误，报覆盖率不报失败）。"""
    docir = load_blocks(paper_id)
    blocks: list[dict] = []
    covered = 0
    details: list[dict] = []
    rows = db.query("SELECT block_id, text FROM translations WHERE paper_id=? AND lang=?",
                    (paper_id, lang))
    for r in rows:
        bid = str(r["block_id"] or "")
        src = _block_text(docir, bid)
        if not src:
            continue
        terms = hit_terms(src)
        dst = str(r["text"] or "")
        missing = [t for t in terms
                   if str(t.get("translation") or "") and
                   str(t["translation"]) not in dst]
        blocks.append({"block_id": bid, "terms": len(terms),
                       "missing": [t["term"] for t in missing]})
        covered += 1 if not missing else 0
        details.extend({"block_id": bid, "term": t["term"],
                        "translation": t["translation"]} for t in missing)
    n = len(blocks)
    return {"paper_id": paper_id, "lang": lang, "blocks": n,
            "coverage": round(covered / n, 3) if n else None,
            "missing_details": details[:50]}
