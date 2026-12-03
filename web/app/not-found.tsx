import Link from "next/link";
import { ArrowRight } from "@/components/icons";

/** v4：404——装订册外的一页（empty-state 基元组合 + .page-fill 视口居中，无页面级样式）。 */
export default function NotFound() {
  return (
    <div className="page">
      <div className="page-inner page-fill">
        <div className="empty-state">
          <div className="stat-value">404</div>
          <b>此页尚未印出</b>
          <p className="kv">你找的页面不在装订册里——也许被归档，或从未存在。</p>
          <Link href="/library" className="btn">回到文献库 <ArrowRight size={16} /></Link>
        </div>
      </div>
    </div>
  );
}
