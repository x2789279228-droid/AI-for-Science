/** localStorage 安全读写（禁用站点数据 / 隐私模式 / 配额满时裸访问会抛异常）。
 *  存储不可用时功能降级为「本次会话内不持久化」，不能让调用方——尤其是 API 客户端——
 *  整个崩掉。读写各处原先 try/catch 与裸访问混用，这里给统一口径。 */
export const lsGet = (key: string): string | null => {
  try { return localStorage.getItem(key); } catch { return null; }
};

export const lsSet = (key: string, value: string): void => {
  try { localStorage.setItem(key, value); } catch { /* 存储不可用：本次会话内不持久化 */ }
};

export const lsRemove = (key: string): void => {
  try { localStorage.removeItem(key); } catch { /* 忽略 */ }
};
