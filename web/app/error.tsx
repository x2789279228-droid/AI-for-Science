"use client";

import { useEffect } from "react";
import Link from "next/link";
import { AlertCircle, ArrowRight } from "@/components/icons";

/** 路由级错误边界（Next app router）：页面渲染期抛错时兜住。此前没有 error.tsx——
 *  任一页面的运行时异常都落到框架默认页（生产是整块空白 / 开发是堆栈页），
 *  导航壳也一起没了。这里保住外壳，给出原因与两条出路。 */
export default function RouteError({
  error, reset,
}: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { console.error(error); }, [error]);
  return (
    <div className="page">
      <div className="page-inner page-fill">
        <div className="empty-state" role="alert" data-testid="route-error">
          <span className="empty-icon"><AlertCircle size={22} /></span>
          <b>这一页出了点问题</b>
          <p className="kv">页面渲染时发生错误，可重试；若反复出现，请回到问答页继续其他工作。</p>
          {/* 原始错误信息不直接暴露给用户（可能含内部路径/堆栈线索），完整信息进控制台；
              只展示 digest 供报障时对账 */}
          {error.digest && <p className="kv muted">错误编号：{error.digest}</p>}
          <div className="empty-actions">
            <button type="button" className="btn" onClick={reset}>重试</button>
            <Link href="/" className="btn ghost">回到问答 <ArrowRight size={16} /></Link>
          </div>
        </div>
      </div>
    </div>
  );
}
