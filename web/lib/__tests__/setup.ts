/**
 * Vitest 全局 setup：每个用例后卸载 React 树，避免 jsdom 跨用例残留
 * （document 上的节点/事件监听会污染下一个用例的选择器断言）。
 */
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(() => {
  cleanup();
});
