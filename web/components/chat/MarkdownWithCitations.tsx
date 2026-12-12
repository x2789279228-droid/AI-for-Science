"use client";

/**
 * ChatGLM 式回答正文：Markdown 实时渲染 + [E#] 引用锚点融合。
 * - react-markdown（默认转义原始 HTML，无 dangerouslySetInnerHTML）
 * - remark-gfm：表格/任务列表；remark-math + rehype-katex：论文公式（katex 已有依赖）
 * - 自定义 rehype 插件：非 code 上下文的文本节点按 /\[E\d+\]/ 切分为 chip（data-eid），
 *   容器 onClick 事件委托弹原文溯源浮层——流式与 final 后同一组件，流式期不再裸显 [E1]
 */
import { Children, isValidElement, memo, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import type { Anchor, MemoryAnchor } from "@/lib/api";
import { copyText } from "@/lib/api";
import { Check, Copy } from "@/components/icons";

/** hast Element 节点（仅声明插件实际触碰的字段，避免引入 hast 全量类型）。 */
interface HastNode {
  type?: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
}

const EID_SPLIT = /(\[(?:E|M)\d+\])/g;
const EID_EXACT = /^\[(?:E|M)\d+\]$/;

/** 文本节点切分插件：[E#]/[M#] → span.anchor-chip[data-eid]；code/pre 内保持原样。
 *  M#（模块七记忆引用）加 m-cite 类：视觉上与论文证据 E# 区分（描边用 accent 色）。 */
function rehypeCitations() {
  return (tree: HastNode) => {
    const visit = (node: HastNode, inCode: boolean) => {
      if (!node || !Array.isArray(node.children)) return;
      const inCodeNext = inCode || node.tagName === "code" || node.tagName === "pre";
      const next: HastNode[] = [];
      for (const child of node.children) {
        if (!inCodeNext && child.type === "text" && child.value
          && (child.value.includes("[E") || child.value.includes("[M"))) {
          for (const part of child.value.split(EID_SPLIT)) {
            if (!part) continue;
            if (EID_EXACT.test(part)) {
              const isMem = part.startsWith("[M");
              next.push({
                type: "element", tagName: "span",
                properties: {
                  className: ["anchor-chip", "num", "md-cite", ...(isMem ? ["m-cite"] : [])],
                  "data-eid": part,
                },
                children: [{ type: "text", value: part }],
              });
            } else {
              next.push({ type: "text", value: part });
            }
          }
        } else {
          visit(child, inCodeNext);
          next.push(child);
        }
      }
      node.children = next;
    };
    visit(tree, false);
  };
}

interface Props {
  text: string;
  anchors?: Record<string, Anchor>;
  /** 模块七：[M#] 的锚点表（final.memory_anchors）。缺省时 M 芯片只能灰显——点击没有可回放的内容。 */
  memoryAnchors?: Record<string, MemoryAnchor>;
  onEvidence?: (eid?: string, anchor?: Anchor, quote?: string) => void;
  /** 模块七：[M#] 点击 → 会话回放（编号空间与 E# 独立）。 */
  onMemory?: (mid: string) => void;
  /** 流式中：尾部打字光标（ChatGLM ▍）。 */
  streaming?: boolean;
}

/** react-markdown 传给自定义组件的附加属性（node 不得透传到 DOM）。 */
type MdComponentProps<P> = P & { node?: unknown };

/** 外链（模块级稳定组件，评审 D2）：node 剔除后再展开，避免未知属性进 DOM。 */
function ExternalLink({ node: _node, ...rest }: MdComponentProps<
  React.ClassAttributes<HTMLAnchorElement> & React.HTMLAttributes<HTMLAnchorElement>>) {
  return <a {...rest} target="_blank" rel="noreferrer" />;
}

type FreshSpanProps = MdComponentProps<
  React.ClassAttributes<HTMLSpanElement> & React.HTMLAttributes<HTMLSpanElement>
  & { "data-eid"?: string }>
  & {
    anchorsRef?: React.RefObject<Record<string, Anchor> | undefined>;
    memoryRef?: React.RefObject<Record<string, MemoryAnchor> | undefined>;
    readyRef?: React.RefObject<boolean>;
  };

/** 引用 chip（模块级稳定组件，评审 D2）：此前该组件在渲染函数内定义，每次渲染
 *  身份都变，流式输出时正文里所有 span（含 KaTeX 公式输出）被反复重挂载（闪烁）；
 *  anchors 经 ref 读取（流式增量不换组件身份）。 */
function FreshSpan({ node: _node, anchorsRef, memoryRef, readyRef, children, ...rest }: FreshSpanProps) {
  // 时序生态（第 5 步）：按 data-eid 查锚点，超窗/有新版/被更晚引用的引用 chip
  // 加 data-fresh 与说明（悬停可读）；视觉只加 6px 圆点（数据密集区不加装饰）
  const eid = String(rest["data-eid"] ?? "").replace(/^\[|\]$/g, "");
  const isMem = eid.startsWith("M");
  // 锚点表尚未下发（流式定稿前）：芯片只是等待，不下「不可用」的结论
  const pending = !readyRef?.current;
  const a = eid && !isMem ? anchorsRef?.current?.[eid] : undefined;
  // 定稿已到、这一枚却在锚点表里查无此号：点了没有可打开的内容，如实标成不可点
  // （此前整篇一个口径——只要有锚点，所有芯片都是可点样式，点下去无声无息）
  const unresolved = !pending && (isMem ? !memoryRef?.current?.[eid] : !a);
  const fresh = a && (a.in_window === false
    || !!a.superseded_by || (a.cited_by_newer ?? 0) > 0);
  // 键盘可达：可点的引用是按钮（Tab 可达、Enter / 空格激活，见容器 onKeyDown 委托）；
  // 等待锚点与查无此号的如实标成不可用、不进 Tab 序。此前只是裸 span + 鼠标点击——
  // 「点引用看原文」是溯源问答的头号功能，键盘与读屏用户却一枚都打不开
  const a11y = !eid ? {} : (pending || unresolved)
    ? { "aria-disabled": true }
    : { role: "button", tabIndex: 0,
        "aria-label": isMem ? `记忆引用 ${eid}：查看当时的会话` : `引用 ${eid}：查看原文出处` };
  if (!fresh && !unresolved) return <span {...rest} {...a11y}>{children}</span>;
  if (unresolved) {
    return <span {...rest} {...a11y} data-clickable="0"
      title="引用不可用：定稿里没有这一条的锚点记录">{children}</span>;
  }
  const note = a!.in_window === false
    ? "发表年份超出所问时间窗"
    : a!.superseded_by
      ? "该论文有新版本"
      : `库内 ${a!.cited_by_newer} 篇更晚论文引用了它`;
  return <span {...rest} {...a11y} data-fresh={note} title={note}>{children}</span>;
}

/** 递归取出 React 子树里的纯文本（复制代码块用）。 */
function nodeText(node: React.ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join("");
  if (isValidElement<{ children?: React.ReactNode }>(node)) return nodeText(node.props.children);
  return "";
}

type PreProps = MdComponentProps<React.HTMLAttributes<HTMLPreElement>>;

/** 代码块（模块级稳定组件）：语言标签 + 复制钮 + 等宽正文。
 *  react-markdown 把 <code> 作为 pre 的唯一子元素传入，语言取自 code.className。 */
function CodeBlock({ node: _node, children, ...rest }: PreProps) {
  const [copied, setCopied] = useState(false);
  const codeEl = Children.toArray(children).find((c) => isValidElement(c)) as
    React.ReactElement<{ className?: string; children?: React.ReactNode }> | undefined;
  const lang = (codeEl?.props.className ?? "").match(/language-([\w-]+)/)?.[1] ?? "";
  const onCopy = async () => {
    const ok = await copyText(nodeText(codeEl?.props.children));
    setCopied(ok);
    window.setTimeout(() => setCopied(false), 1600);
  };
  return (
    <div className="code-block">
      <div className="code-block-head">
        <span className="code-lang">{lang || "代码"}</span>
        <button type="button" className="icon-btn sm" onClick={onCopy}
          aria-label="复制代码" title="复制代码">
          {copied ? <Check size={16} /> : <Copy size={16} />}
        </button>
      </div>
      <pre {...rest}>{children}</pre>
    </div>
  );
}

function MarkdownWithCitationsImpl({
  text, anchors, memoryAnchors, onEvidence, onMemory, streaming,
}: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const hasAnchors = !!anchors && Object.keys(anchors).length > 0;
  const hasMemory = !!memoryAnchors && Object.keys(memoryAnchors).length > 0;
  // ready = 定稿的锚点表已到（论文证据或记忆任一）。由记忆作答的回答没有 E 锚点，
  // 只看 E 的话它的 M 芯片永远停在「等待」的灰显态
  const ready = hasAnchors || hasMemory;
  const plugins = useMemo(() => ({ remark: [remarkGfm, remarkMath], rehype: [rehypeKatex, rehypeCitations] }), []);
  // 评审 D2：组件表一次构建（恒等稳定），anchors 最新值经 ref 进入 FreshSpan
  const anchorsRef = useRef(anchors);
  anchorsRef.current = anchors;
  const memoryRef = useRef(memoryAnchors);
  memoryRef.current = memoryAnchors;
  const readyRef = useRef(ready);
  readyRef.current = ready;
  const components = useMemo(() => ({
    a: ExternalLink,
    pre: CodeBlock,
    span: (p: FreshSpanProps) => (
      <FreshSpan {...p} anchorsRef={anchorsRef} memoryRef={memoryRef} readyRef={readyRef} />
    ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), []);

  // 事件委托：点击 [E#] chip → 原文浮层；[M#] chip → 会话回放（模块七）。
  // 锚点未到（流式中/降级）或查无此号的 chip 标了 data-clickable="0"，点击不响应。
  // 注意 anchors 键为 "E3"（无括号，见后端 build_anchors），data-eid 存的是原文 "[E3]" 需归一化
  const activate = (el: HTMLElement) => {
    const eid = (el.getAttribute("data-eid") ?? "").replace(/^\[|\]$/g, "");
    if (eid.startsWith("M")) {
      if (onMemory && memoryAnchors?.[eid]) onMemory(eid);
      return;
    }
    const a = anchors?.[eid];
    if (a) onEvidence?.(eid, a);
  };
  const chipOf = (target: EventTarget | null): HTMLElement | null => {
    const el = (target as HTMLElement | null)?.closest?.("[data-eid]") as HTMLElement | null;
    return el && el.dataset.clickable !== "0" ? el : null;
  };
  const handleClick = (e: React.MouseEvent) => {
    const el = chipOf(e.target);
    if (el) activate(el);
  };
  // 键盘激活（chip 自带 role="button" + tabIndex）：Enter / 空格等同点击。
  // 空格要拦默认行为，否则页面跟着滚动；输入法合成中的 Enter 是确认候选，不响应
  const handleKeyDown = (e: React.KeyboardEvent) => {
    if ((e.key !== "Enter" && e.key !== " ") || e.nativeEvent.isComposing) return;
    const el = chipOf(e.target);
    if (!el) return;
    e.preventDefault();
    activate(el);
  };

  return (
    <div ref={rootRef} className={`md-body${ready ? " ready" : ""}`}
      onClick={handleClick} onKeyDown={handleKeyDown}>
      <ReactMarkdown
        remarkPlugins={plugins.remark}
        rehypePlugins={plugins.rehype}
        components={components}
      >
        {text}
      </ReactMarkdown>
      {streaming && <span className="type-cursor" aria-hidden />}
    </div>
  );
}

/** 流式高密度更新下按 text/anchors 浅比较跳过重复渲染。 */
const MarkdownWithCitations = memo(MarkdownWithCitationsImpl);
export default MarkdownWithCitations;
