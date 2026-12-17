import { QueryClient } from "@tanstack/react-query";

/** 模块级单例：供非组件链路（如 chatPending store）在后台完成请求后 invalidate。 */
export const queryClient = new QueryClient();
