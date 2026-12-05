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
import type { Anchor } from "@/lib/api";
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
  onEvidence?: (eid?: string, anchor?: Anchor, quote?: string) => void;
  /** 模块七：[M#] 点击 → 会话轮次回放（编号空间与 E# 独立）。 */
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
  & { anchorsRef?: React.RefObject<Record<string, Anchor> | undefined> };

/** 引用 chip（模块级稳定组件，评审 D2）：此前该组件在渲染函数内定义，每次渲染
 * 身份都变，流式输出时正文里所有 span（含 KaTeX 公式输出）被反复重挂载（闪烁）；
 * anchors 经 ref 读取（流式增量不换组件身份）。 */
function FreshSpan({ node: _node, anchorsRef, children, ...rest }: FreshSpanProps) {
  // 时序生态（第 5 步）：按 data-eid 查锚点，超窗/有新版/被更晚引用的引用 chip
  // 加 data-fresh 与说明（悬停可读）；视觉只加 6px 圆点（数据密集区不加装饰）
  const eid = String(rest["data-eid"] ?? "").replace(/^\[|\]$/g, "");
  const anchors = anchorsRef?.current;
  const a = eid && !eid.startsWith("M") ? anchors?.[eid] : undefined;
  const fresh = a && (a.in_window === false
    || !!a.superseded_by || (a.cited_by_newer ?? 0) > 0);
  if (!fresh) return <span {...rest}>{children}</span>;
  const note = a!.in_window === false
    ? "发表年份超出所问时间窗"
    : a!.superseded_by
      ? "该论文有新版本"
      : `库内 ${a!.cited_by_newer} 篇更晚论文引用了它`;
  return <span {...rest} data-fresh={note} title={note}>{children}</span>;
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

function MarkdownWithCitationsImpl({ text, anchors, onEvidence, onMemory, streaming }: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const hasAnchors = !!anchors && Object.keys(anchors).length > 0;
  const plugins = useMemo(() => ({ remark: [remarkGfm, remarkMath], rehype: [rehypeKatex, rehypeCitations] }), []);
  // 评审 D2：组件表一次构建（恒等稳定），anchors 最新值经 ref 进入 FreshSpan
  const anchorsRef = useRef(anchors);
  anchorsRef.current = anchors;
  const components = useMemo(() => ({
    a: ExternalLink,
    pre: CodeBlock,
    span: (p: FreshSpanProps) => <FreshSpan {...p} anchorsRef={anchorsRef} />,
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), []);

  // 事件委托：点击 [E#] chip → 原文浮层；[M#] chip → 会话回放（模块七）。
  // 无锚点数据（流式中/降级）时 chip 灰显不可点。
  // 注意 anchors 键为 "E3"（无括号，见后端 build_anchors），data-eid 存的是原文 "[E3]" 需归一化
  const handleClick = (e: React.MouseEvent) => {
    const el = (e.target as HTMLElement).closest("[data-eid]") as HTMLElement | null;
    if (!el) return;
    const eid = (el.getAttribute("data-eid") ?? "").replace(/^\[|\]$/g, "");
    if (eid.startsWith("M")) {
      if (onMemory) onMemory(eid);
      return;
    }
    const a = anchors?.[eid];
    if (a) onEvidence?.(eid, a);
  };

  return (
    <div ref={rootRef} className={`md-body${hasAnchors ? " ready" : ""}`} onClick={handleClick}>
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
