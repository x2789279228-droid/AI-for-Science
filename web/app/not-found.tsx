import Link from "next/link";

/** v3 极简 404。 */
export default function NotFound() {
  return (
    <div className="page">
      <div className="empty-state" style={{ padding: "96px 0" }}>
        <div style={{ fontSize: 40, fontWeight: 700, letterSpacing: "-0.02em" }}>404</div>
        <b>此页尚未印出</b>
        <p className="kv" style={{ color: "var(--ink-2)" }}>
          你找的页面不在装订册里——也许被归档，或从未存在。
        </p>
        <Link href="/library" className="btn">回到文献库 →</Link>
      </div>
    </div>
  );
}
