"""V3 · 充分性与冲突推理（方案 V3 步骤 1-3）。

assess_sufficiency：回答「证据够不够回答这个问题」。判定是问题相关的——复用 planner 的子问题
（aspects），不硬编码。三类信号，全部零额外 LLM 调用：
  1. 检索面：子问题有命中证据（证据块的 aspects/aspect 标签），或 verifier judge 点名了支撑
     证据编号。**judge 说「可答」却没给证据编号，不再算覆盖**（2026-12-25 前的洞：只要键存在
     就算覆盖，空数组也放行）；
  2. 论断面：有 supported 论断落在该子问题上（claim 文本与子问题共享关键词）；
  3. 答案自述：QA 提示词规则 3 要求把答不了的子问题单列在「未能回答的部分」。解析这一节，
     和子问题对得上的条目即为缺失面——这是「检索命中 ≠ 可回答」的语义补判，不用再调模型。
没有子问题结构时（单跳 / 快路径）：只认「问的就是这件事、答案自己单列没答」的缺失
（条目与问题本身共享关键词才算；模型主动补充的「细节未说明」不算），其余 sufficient——
不造「假不充分」。

verdict：sufficient（全部覆盖）/ partial（部分）/ insufficient（全部无据）；confidence = 覆盖面比例。

detect_conflicts：回答自身 claims 的确定性冲突检测——复用 V2 claims.relations 的
rule_relation（同主体同指标数值不一致 → contradicts，改述数值相同不误报）；
LLM 语义冲突档未启用（source 如实标 rule）；版本差异/实验条件不同的区分需要
claim 级版本元数据（V2 已登记缺口），当前规则天然只命中「同语境数值不一致」，
改述与版本差异按设计不误报。

冲突并列规则（qa.yaml conflict_note）在 regen 轮注入——首轮生成时冲突尚未产生
（claims 在答案之后），只有定向重生成轮能把上轮冲突告知模型并列双方。
"""
from __future__ import annotations

import re
from itertools import combinations

from .claims.relations import rule_relation

# 「未能回答的部分」小节：标题行——可带 markdown 标题号、序号（「二、」「（二）」）、加粗或
# 方括号；标题只吃到冒号为止（模型常把第一条写在同一行：「未能回答的部分：文档未明确说明：X」，
# 整行当标题会把这条吞掉）。其后的列表项 / 短段落到下一个标题为止
_UNANSWERED_HEAD = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[一二三四五六七八九十\d]{1,3}[、.．)）]\s*"
    r"|[（(][一二三四五六七八九十\d]{1,3}[)）]\s*)?(?:\*\*|__|\[|【)?\s*"
    r"未能回答的部分[^\n:：]*[:：]?", re.MULTILINE)
_NEXT_HEAD = re.compile(r"^\s*(?:#{1,6}\s|---+\s*$)", re.MULTILINE)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.、)]|[（(]\d{1,2}[)）])\s*")
_PREFIX = re.compile(
    r"^(?:文档|论文|证据|原文|片段|检索到的内容|现有文档|现有证据)?"
    r"(?:未明确说明|未明确回应|未提及|未涉及|未报告|未给出|未能回答|未找到|无法回答|未说明)"
    r"\s*[:：]?\s*")
# 「未能回答的部分：无。」——小节存在但没有条目，不是缺失
_NONE_ITEMS = {"无", "暂无", "没有", "无缺失", "没有缺失", "无内容", "暂无内容", "无未能回答的部分",
               "无未能回答的内容", "全部已回答", "全部可答", "均已回答", "均已覆盖"}
_FIRST_CLAUSE = re.compile(r"[。，；;].*$")
# 「1.4b」「GPT-3」「top-1」「WMT14」整段算一个词：拆开会让「图 1.4」对上「图 1.4b」（子图是另一件事）
_LATIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*(?:\.[A-Za-z0-9]+)*")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
# 泛词：出现在几乎每个检索面与缺失条目里，不能作为「说的是同一件事」的证据
_STOP = {"model", "models", "paper", "the", "and", "for", "with", "data", "table", "figure",
         "section", "results", "result", "method", "methods", "task", "tasks", "dataset",
         "training", "train", "performance", "具体", "细节", "相关", "内容", "是否", "存在",
         "其他", "未明", "明确", "说明", "文档", "论文"}


def parse_unanswered(answer: str) -> list[str]:
    """解析答案末尾「未能回答的部分」小节的条目（去列表符号与「文档未明确说明：」前缀）。

    小节之外、自成一句的「文档未明确说明：X」（模型把没答的部分写在自定义小标题下，如
    「### 训练硬件」）同样算自述缺失。"""
    text = str(answer or "")
    m = _UNANSWERED_HEAD.search(text)
    if not m:
        return _inline_items(text)
    rest = text[m.end():]
    nxt = _NEXT_HEAD.search(rest)
    body = rest[:nxt.start()] if nxt else rest
    items: list[str] = []
    for raw in body.splitlines():
        line = _BULLET.sub("", raw).strip()
        if not line or (line.startswith("**") and line.endswith("**") and len(line) < 40):
            continue                      # 空行 / 加粗小标题
        # 条目只取第一分句：模型常在缺失项后面接一句解释（「…TPU 数量。检索到的内容仅提及 8 块
        # GPU…」「…TPU 数量，现有资料仅提及…」），解释里的其它专名会让条目对不上它本来对应的子问题
        item = _FIRST_CLAUSE.sub("", _PREFIX.sub("", line)).strip(" 。.；;，,")
        if len(item) >= 4 and item not in _NONE_ITEMS:
            items.append(item)
    return items + [x for x in _inline_items(text) if x not in items]


# 自成一句的自述缺失（必须带冒号：「文档未明确说明：X」；「文档未说明 X 的细节，但…」这类让步句不算）
_INLINE_DECL = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\*\*)?(?:文档|论文|证据|原文|现有证据|检索到的内容|片段)?"
    r"(?:未明确说明|未提及|未报告|未给出|未能回答|未找到|无法回答|未说明)\s*[:：]\s*(.+)$")


def _inline_items(text: str) -> list[str]:
    out: list[str] = []
    for raw in text.splitlines():
        mm = _INLINE_DECL.match(raw)
        if not mm:
            continue
        item = _FIRST_CLAUSE.sub("", mm.group(1)).strip(" 。.；;，,")
        if len(item) >= 4 and item not in _NONE_ITEMS and item not in out:
            out.append(item)
    return out


def _terms(text: str) -> tuple[set[str], set[str]]:
    """(拉丁词 / 数字（小写）, 汉字二元组)。"""
    latin = {t.lower() for t in _LATIN.findall(text)} - _STOP
    latin = {t for t in latin if len(t) >= 2 or t.isdigit()}   # 单字母没区分度；数字都留
    cjk = "".join(_CJK.findall(text))
    bigrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)} - _STOP
    return latin, bigrams


def _matches(item: str, target: str) -> bool:
    """item（答案单列的缺失条目 / 论断）说的就是 target（子问题或问题）这件事。

    - 共享拉丁词 / 数字（TPU / BERT / 3.5），且 target 没有汉字或只有一个汉字二元组（「TPU 数量」
      这种短语）→ 是；
    - 共享拉丁词但 target 有多个汉字二元组 → 汉字也要对上一半（防「同一实体的不同细节」误配：
      「BERT 的训练时长细节」对不上「BERT 的参数量」）；条目没有引入 target 之外的专名时
      （「训练时使用的 TPU 数量」对「训练时用了多少块 TPU？」——改述把「用了多少块」换成
      「使用的」，一半口径被功能字稀释），再共用一个汉字二元组即算对上；
    - 纯汉字：target 的二元组至少 3/4 被覆盖（短问题只有几个二元组，「训练」「了多」这种
      功能字组合撞上两个不算）。"""
    li, bi = _terms(item)
    lt, bt = _terms(target)
    if not (lt or bt):
        return False                   # target 没有任何可辨识的词（如单字母代号）→ 不硬配
    if lt & li:
        if len(bt) <= 1 or not bi or len(bt & bi) * 2 >= len(bt):
            return True
        return li <= lt and bool(bt & bi)
    need = len(bt) if len(bt) <= 2 else max(2, -(-3 * len(bt) // 4))
    return len(bt & bi) >= need


# 问句结尾的疑问词组（「是多少？」「用了多久？」「有哪些？」）：纯汉字条目对回问题时去掉，
# 否则「是多少」这类功能字二元组会把 3/4 覆盖口径稀释掉。只去结尾一组，句中问词保留。
_Q_TAIL = re.compile(
    r"(?:[是有用了为达到]\s*)?(?:多少|多久|多大|多高|多长|什么|哪些|哪个|哪里|为什么|为何|"
    r"怎么样|怎样|如何|几|吗|呢)[\u4e00-\u9fff\s]{0,6}[？?。！!]?\s*$")


def _asks_about(item: str, question: str) -> bool:
    """答案单列的缺失条目说的是不是**问题问过的那件事**（而不是模型主动补充的「细节未说明」）。

    条目里的拉丁词 / 数字全部出自问题（「big 模型训练使用的 TPU 数量」对「…训练用了多少块 TPU？」）
    → 是；条目含问题里没有的专名（「base model 的学习率细节」对「big model 训练了多久？」、
    「图 1.4b」对「图 1.4」）→ 不是；纯汉字条目退回 _matches 的汉字重叠口径（对回去掉结尾疑问词的问题）。
    条目自己另起了一个是非问（「dropout 比例**是否**与子层输出的存在差异」）而问题没这么问 → 不是。"""
    li, _bi = _terms(item)
    lq, _bq = _terms(question)
    if _YESNO_ITEM.search(item) and not _YESNO_QUESTION.search(question):
        return False
    if li:
        return li <= lq
    return _matches(item, _Q_TAIL.sub("", question))


# 条目另起的是非问（「是否…」「有没有…」「…存在差异 / 是否一致」）；问题本身是是非问时（「真的能…吗」）不算另起
_YESNO_ITEM = re.compile(r"是否|有没有|能否|可否|能不能|可不可以|存在(?:着)?(?:明显|显著|本质)?(?:的)?(?:差异|区别|不同)|(?:一致|一样|相同)(?:吗|呢)")
_YESNO_QUESTION = re.compile(r"吗|是否|有没有|能否|可否|能不能|可不可以|真的")


def _answers_item(supported: list[str], item: str, question: str) -> bool:
    """supported 论断已经答掉了条目所问的那件事——模型答完又在「未能回答的部分」补一句
    「…的细节 / 统计口径未说明」不算缺失。

    两个条件（专名与汉字都取**全部** supported 论断的并集：定义与结论常拆在两条论断里）：
    条目的专名（拉丁词 / 数字）论断里都有（问了 TPU、论断只说 GPU → 没答到）；条目里出自
    问题的那部分汉字二元组，论断对上一半以上（「ViT 的代码仓库许可证」对「ViT 采用 1D
    位置嵌入」：只撞上「采用」一个）。"""
    li, bi = _terms(item)
    _lq, bq = _terms(question)
    lc: set[str] = set()
    bc: set[str] = set()
    for c in supported or []:
        c_latin, c_cjk = _terms(c)
        lc |= c_latin
        bc |= c_cjk
    # 「BERT」对论断里的「BERT-base」也算有：条目的专名是论断复合专名的一段即可
    if not all(any(t == u or t in u.split("-") for u in lc) for t in li):
        return False
    core = bi & bq
    return not core or len(core & bc) * 2 >= len(core)


def _echoes_question(item: str, question: str) -> bool:
    """条目就是把（单问的）问题复述了一遍：「文档未明确说明：<问题>」。

    专名全对上、问题的汉字二元组也有四分之三在条目里——「BERT 参数量的具体统计口径」只带上了
    问题的一部分（并补了问题没问的「统计口径」），不算复述；两问合写、只有一个问号的问题，
    条目只复述其中一问也不算。"""
    li, bi = _terms(item)
    lq, bq = _terms(question)
    if not lq or not lq <= li:
        return False
    return len(bq & bi) * 4 >= len(bq) * 3


_CLAUSE_SPLIT = re.compile(r"[？?。；;！!]")
_ASK_WORD = re.compile(r"多少|多久|多大|多高|多长|什么|哪|为什么|为何|怎么|怎样|如何|几|吗|呢")


def _single_ask(question: str) -> bool:
    """问题只问一件事：句末标点切出的分句不超过一个，且疑问词至多一个——逗号连写的两问
    （「图展示了什么，许可证是什么」）没有第二个问号，只数标点会把它当成一问。"""
    return len(_CLAUSE_SPLIT.split(question)) <= 2 and len(_ASK_WORD.findall(question)) <= 1


def _supported_texts(claims: list[dict]) -> list[str]:
    return [str(c.get("text") or "") for c in (claims or [])
            if c.get("support") and c.get("status") in ("supported", "needs_check")]


def assess_sufficiency(question: str, aspects: list[str], hits: list[dict],
                       claims: list[dict], *, aspect_verdicts: dict | None = None,
                       answer: str = "") -> dict:
    """SufficiencyReport：{question, verdict, covered[], missing[], confidence, single_hop}。

    有子问题（aspects）：逐面看检索面证据 / supported 论断 / 答案自述缺失（见模块 docstring）；
    没有子问题：只认与问题本身对得上的自述缺失。「子问题」就是原问题本身的（快路径 / 规则路由
    的 aspects=[question]）按没有子问题处理——真跑里它是最常见的形态，整题当一个检索面时
    「命中标签 / 有论断」永远成立，只有答案自述才能看出哪一半没答。"""
    q = str(question or "").strip()
    plan = [a.strip() for a in (aspects or []) if a and a.strip() and a.strip() != q]
    declared = parse_unanswered(answer)
    supported = _supported_texts(claims)
    if not plan:
        single_part = len(_CLAUSE_SPLIT.split(q)) <= 2
        on_question = [c for c in supported if _matches(c, q)]
        asked = []
        for d in declared:
            if not _asks_about(d, q):
                continue
            if single_part and _echoes_question(d, q) and not on_question:
                # 单问的问题被整条列为未答、也没有一条 supported 论断落在问题上 → 引用属于
                # 「相关但不是所问」的证据（问 TPU / 开源协议，引的是 GPU / 方法介绍）→ 全部无据。
                # 这一条优先于下面的「已答掉」判断：整条复述问题的条目不是「补充细节」
                asked.append(d)
            elif not _answers_item(supported, d, q):
                asked.append(d)
        if asked:
            echo = any(_echoes_question(d, q) for d in asked)
            whole = single_part and echo and not on_question
            if not whole and _single_ask(q) and not _answers_item(supported, q, q):
                # 一问的问题被改述着列为未答（「一共使用的 TPU 加速器数量」对「一共用了多少块
                # TPU 加速器？」），且没有一条 supported 论断落到问题上（问的专名论断里不全有）
                # → 同样是整问无据。条目须带上问题里的全部专名：只问到问题一部分的条目
                # （「MLM 是什么」对「NSP 和 MLM 分别是什么」）不算。
                lq = _terms(q)[0]
                whole = any((not lq or lq <= _terms(d)[0]) for d in asked)
            cited = bool(re.search(r"\[E\d+\]", answer or "")) or bool(supported)
            return {"question": question, "verdict": "insufficient" if whole or not cited else "partial",
                    "covered": [], "missing": asked, "confidence": 0.0, "single_hop": True,
                    "missing_source": "answer_declared"}
        return {"question": question, "verdict": "sufficient", "covered": [],
                "missing": [], "confidence": 1.0, "single_hop": True}
    verdicts = aspect_verdicts or {}
    answerable = verdicts.get("answerable") if isinstance(verdicts.get("answerable"), dict) else {}
    unanswerable = {str(a).strip() for a in (verdicts.get("unanswerable") or [])}
    tagged: set[str] = set()
    for h in hits or []:
        for a in (h.get("aspects") or [h.get("aspect")]):
            if a:
                tagged.add(a)
    judged = bool(answerable)          # verifier judge 跑过：逐面结论优先于机械标签
    covered: list[str] = []
    missing: list[str] = []
    for a in plan:
        if any(_matches(c, a) for c in supported):
            covered.append(a)          # 已答出：有 supported 论断落在这一面（模型补充的「细节未说明」不改判）
        elif a in unanswerable or any(_matches(d, a) for d in declared):
            missing.append(a)          # judge 判不可答 / 答案自己单列为未能回答
        elif judged and a in answerable and answerable[a]:
            covered.append(a)          # judge 判可答且点名了证据编号
        elif not judged and a in tagged:
            covered.append(a)          # 没 judge：命中标签
        else:
            missing.append(a)          # 没有任何证据支撑（judge 说可答却没给证据的不算覆盖）
    ratio = len(covered) / len(plan)
    verdict = "sufficient" if not missing else "partial" if covered else "insufficient"
    return {"question": question, "verdict": verdict, "covered": covered, "missing": missing,
            "confidence": round(ratio, 3), "single_hop": False}


def detect_conflicts(claims: list[dict]) -> list[dict]:
    """回答自身 claims 的确定性冲突对（i<j 每对至多一次）。

    复用 V2 rule_relation（source=rule 如实标）；带双方 claim 下标、文本与
    首证据定位——前端并列展示与审计的形状。"""
    conflicts: list[dict] = []
    for ia, ib in combinations(range(len(claims)), 2):
        ta, tb = str(claims[ia].get("text") or ""), str(claims[ib].get("text") or "")
        rel = rule_relation(ta, tb)
        if rel is None or rel.get("relation") != "contradicts":
            continue
        sa = (claims[ia].get("support") or [{}])[0]
        sb = (claims[ib].get("support") or [{}])[0]
        conflicts.append({
            "claim_a": ia, "claim_b": ib,
            "text_a": ta, "text_b": tb,
            "evidence_a": {"eid": sa.get("eid"), "chunk_id": sa.get("chunk_id"),
                           "page": sa.get("page")},
            "evidence_b": {"eid": sb.get("eid"), "chunk_id": sb.get("chunk_id"),
                           "page": sb.get("page")},
            "relation": "contradicts",
            "confidence": rel.get("confidence"),
            "source": rel.get("relation_source", "rule"),
        })
    return conflicts
