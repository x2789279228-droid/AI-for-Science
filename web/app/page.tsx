"use client";

/**
 * v3 首页 = 对话优先（Kimi 模式）：原 /chat 的对话屏平移至此为首屏，
 * /chat 经服务端 redirect 携带全部查询参数落回本页。
 */
import { Suspense } from "react";
import ChatScreen from "@/components/chat/ChatScreen";

export default function ChatHomePage() {
  return (
    <Suspense fallback={null}>
      <ChatScreen />
    </Suspense>
  );
}
