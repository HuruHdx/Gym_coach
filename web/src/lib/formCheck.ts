export type FormCheckTaskItem = {
  id: string;
  status: string;
  exercise_mode: string;
  exercise_name: string | null;
  weight_kg: number | null;
  camera_view?: string | null;
  created_at: string | null;
  precheck_level: string | null;
  error_message: string | null;
};

export const MODE_LABEL: Record<string, string> = {
  squat: "深蹲",
  deadlift: "硬拉",
  bench: "卧推",
  lat_pulldown: "高位下拉",
};

const BASE_VIEW_LABEL: Record<string, string> = {
  side: "侧方视角",
  oblique: "斜前视角",
  front: "正面视角",
  back: "背面视角",
};

export function viewLabel(mode: string | null | undefined, view: string | null | undefined): string {
  if (!view) return "";
  if (mode === "squat" && view === "front") return "正背视角";
  return BASE_VIEW_LABEL[view] || "";
}

export function statusLabel(status: string): string {
  return (
    {
      uploading: "未完成",
      queued: "排队中",
      running: "分析中",
      rendering: "渲染中",
      needs_confirm: "待确认",
      done: "已完成",
      rejected: "未通过",
      failed: "失败",
    }[status] || status
  );
}

export function statusBadgeClass(status: string): string {
  if (status === "done") return "bg-done-bg text-ok";
  if (status === "rejected" || status === "uploading" || status === "needs_confirm") {
    return "bg-warn/15 text-warn";
  }
  if (status === "failed") return "bg-danger/15 text-danger";
  return "bg-[var(--accent-soft)] text-accent-text";
}

export function formatFormCheckTime(iso: string | null, withYear = false): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso.replace("T", " ").replace("Z", "");
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  const datePart = withYear
    ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    : `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return `${datePart} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formCheckErrorMessage(err: unknown, fallback = "操作失败，请稍后重试"): string {
  const raw = err instanceof Error ? err.message : String(err);
  const jsonStart = raw.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(jsonStart)) as { detail?: string };
      if (parsed.detail) return parsed.detail;
    } catch {
      /* ignore */
    }
  }
  return raw.replace(/^\d+:\s*/, "") || fallback;
}
