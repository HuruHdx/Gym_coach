import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowUp,
  Camera,
  Check,
  Dumbbell,
  Loader2,
  Mic,
  PersonStanding,
  RefreshCw,
  Sparkles,
  StretchHorizontal,
  Utensils,
  Video,
  X,
} from "lucide-react";
import { api, resetCoachChat, resolveMediaUrl } from "../lib/api";
import {
  VISION_MAX_IMAGES,
  isVideoFile,
  uploadCompressedChatImages,
  type UploadedChatImage,
} from "../lib/imageCompress";
import {
  VOICE_MAX_SEC,
  VoiceRecorder,
  transcribeVoiceAudio,
} from "../lib/voiceRecorder";
import { hapticLight } from "../lib/native";
import { toDateKey } from "../lib/trainingAnalytics";
import { COACH_NAME } from "../lib/brand";
import { BackButton, goBackOr } from "../components/BackButton";
import { ChatRichText } from "../components/ChatRichText";
import { CoachMark } from "../components/CoachMark";
import { DraftCard } from "../components/DraftCard";
import { ExerciseRefCards } from "../components/ExerciseRefCards";
import { MealDraftCard } from "../components/MealDraftCard";
import { MealPlanCard } from "../components/MealPlanCard";
import { MessageFeedback } from "../components/MessageFeedback";
import { PlanRecommendCard } from "../components/PlanRecommendCard";
import { ProfileConfirmCard } from "../components/ProfileConfirmCard";
import { feedbackError, toast } from "../feedback";
import {
  coachScopeKey,
  reviewScopeKey,
  useChatPendingStore,
  type ChatDraftSnapshot,
} from "../store/chatPending";
import type {
  CardBlock,
  ChatAttachment,
  ConversationMessage,
  ConversationState,
  Profile,
  Suggestion,
  TrainingSession,
} from "../types";

type ChatMessage =
  | {
      id: string;
      role: "user";
      text: string;
      attachments?: ChatAttachment[];
      createdAt?: number;
    }
  | {
      id: string;
      role: "thinking";
      step: string;
      elapsedSec: number;
      streamText?: string;
    }
  | {
      id: string;
      role: "assistant";
      text: string;
      elapsedSec?: number;
      card?: CardBlock;
      /** 同条回复附加卡（如草稿后的相关模板） */
      companionCards?: CardBlock[];
      /** 气泡内嵌档案确认附属卡 */
      profileConfirm?: CardBlock;
      suggestions?: Suggestion[];
      awaitingConfirm?: boolean;
      traceId?: number | null;
      turnId?: number | null;
      createdAt?: number;
    };

type CoachAction = {
  id: string;
  tier: "primary" | "secondary";
  title: string;
  sub: string;
  icon: ReactNode;
} & (
  | { kind: "prompt"; prompt: string }
  | { kind: "nav"; to: string }
  | { kind: "focus_meal" }
  | { kind: "soon" }
);

const iconCls = "h-4 w-4";

function cardMatchesToday(card: CardBlock, session: TrainingSession | null | undefined) {
  if (!session || (session.status !== "active" && session.status !== "done")) return false;
  const onCard = [...new Set(card.items.map((item) => item.title.trim()))]
    .filter(Boolean)
    .sort();
  const adopted = [...new Set(session.sets.map((set) => set.exercise_name.trim()))].filter(Boolean).sort();
  return onCard.length > 0 && onCard.length === adopted.length && onCard.every((name, index) => name === adopted[index]);
}

function turnIdOf(messageId: string, turnId?: number | null) {
  if (turnId) return turnId;
  const matched = /^db-a-(\d+)$/.exec(messageId);
  return matched ? Number(matched[1]) : null;
}

function isDraftLocked(status: string | undefined) {
  return status === "confirmed" || status === "expired";
}

function createdAtMs(iso: string | null | undefined) {
  if (!iso) return Date.now();
  const t = Date.parse(iso);
  return Number.isFinite(t) ? t : Date.now();
}

function asSuggestions(raw: ConversationMessage["suggestions"]): Suggestion[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const items = raw.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const label = typeof item.label === "string" ? item.label.trim() : "";
    const prompt = typeof item.prompt === "string" ? item.prompt.trim() : "";
    if (!label && !prompt) return [];
    return [{ label: label || prompt, prompt: prompt || label }];
  });
  return items.length ? items : undefined;
}

function asCard(raw: ConversationMessage["card"] | unknown): CardBlock | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const card = raw as CardBlock;
  return { ...card, status: card.status || "draft" };
}

function pickProfileConfirm(
  card: CardBlock | undefined,
  companions: CardBlock[],
): { main?: CardBlock; companions: CardBlock[]; profileConfirm?: CardBlock } {
  let profileConfirm: CardBlock | undefined;
  let main = card;
  if (card?.card_type === "profile_confirm") {
    profileConfirm = card;
    main = undefined;
  }
  const rest: CardBlock[] = [];
  for (const c of companions) {
    if (c.card_type === "profile_confirm" && !profileConfirm) {
      profileConfirm = c;
    } else if (c.card_type !== "profile_confirm") {
      rest.push(c);
    }
  }
  return { main, companions: rest, profileConfirm };
}

function fromApiMessages(rows: ConversationMessage[]): ChatMessage[] {
  return rows.map((row) => {
    if (row.role === "user") {
      return {
        id: row.id,
        role: "user" as const,
        text: row.text,
        attachments: row.attachments,
        createdAt: createdAtMs(row.created_at),
      };
    }
    const card = asCard(row.card);
    const rawCompanions = Array.isArray(card?.meta?.companion_cards)
      ? (card?.meta?.companion_cards as unknown[])
      : [];
    const companionCards = rawCompanions
      .map((item) => asCard(item))
      .filter((item): item is CardBlock => Boolean(item));
    const picked = pickProfileConfirm(card, companionCards);
    // 主卡 meta 里的 companion 已拆出，避免重复
    const mainCard = picked.main
      ? {
          ...picked.main,
          meta: {
            ...(picked.main.meta || {}),
            companion_cards: picked.companions,
          },
        }
      : undefined;
    const suggestions = asSuggestions(row.suggestions);
    return {
      id: row.id,
      role: "assistant" as const,
      text: row.text,
      card: mainCard,
      companionCards: picked.companions.length ? picked.companions : undefined,
      profileConfirm: picked.profileConfirm,
      suggestions,
      awaitingConfirm: Boolean(suggestions?.length) && !mainCard,
      createdAt: createdAtMs(row.created_at),
      turnId: row.turn_id ?? null,
      traceId: row.trace_id ?? null,
    };
  });
}

// 仅在首条 SSE stage 到达前或非流式降级时兜底展示，保持业务中立避免问答/饮食串戏
const THINKING_STEPS = [
  "正在理解你的问题…",
  "正在结合你的档案整理思路…",
  "正在核对相关数据与建议…",
  "正在组织回复…",
];

function buildActions(injuries: string[]): CoachAction[] {
  const knee = injuries.some((item) => item.includes("膝"));
  const lowerBack = injuries.some((item) => item.includes("腰"));
  const guards = [knee ? "膝盖" : "", lowerBack ? "腰" : ""].filter(Boolean);
  const legPrompt = guards.length ? `今天练腿，注意保护${guards.join("和")}` : "今天练腿";
  const chestPrompt = "今天练胸";

  return [
    {
      id: "chest",
      tier: "primary",
      title: "生成胸训",
      sub: "按画像排胸日草稿，可改再采纳",
      icon: <Dumbbell className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: chestPrompt,
    },
    {
      id: "back",
      tier: "primary",
      title: "生成背训",
      sub: "强化背部宽度，带上次重量",
      icon: <StretchHorizontal className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: "今天练背，想强化背部宽度",
    },
    {
      id: "legs",
      tier: "primary",
      title: "练腿安排",
      sub: guards.length ? `已避开 ${guards.join("、")}` : "按恢复窗口排腿日",
      icon: <PersonStanding className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: legPrompt,
    },
    {
      id: "meal-plan",
      tier: "primary",
      title: "今日配餐",
      sub: "按剩余热量与常吃搭配餐食",
      icon: <Utensils className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: "帮我看看今天还剩多少热量和蛋白，结合训练安排推荐一下接下来的饮食搭配",
    },
    {
      id: "review-7d",
      tier: "secondary",
      title: "训饮复盘",
      sub: "近 7 天训练与饮食联合复盘",
      icon: <Sparkles className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: "帮我结合目标复盘一下近 7 天的训练和饮食表现，给点下阶段调整建议",
    },
    {
      id: "form-check",
      tier: "secondary",
      title: "动作分析",
      sub: "上传视频看轨迹与力竭诊断",
      icon: <Video className={iconCls} strokeWidth={1.75} />,
      kind: "nav",
      to: "/training/form-check",
    },
    {
      id: "photo-meal",
      tier: "secondary",
      title: "拍照记餐",
      sub: "发餐食照或语音一键记账",
      icon: <Camera className={iconCls} strokeWidth={1.75} />,
      kind: "focus_meal",
    },
    {
      id: "stretch",
      tier: "secondary",
      title: "拉伸放松",
      sub: "10 分钟全身恢复与拉伸",
      icon: <Activity className={iconCls} strokeWidth={1.75} />,
      kind: "prompt",
      prompt: "帮我排一套 10 分钟全身拉伸放松",
    },
  ];
}

type StagedChatImage = {
  localId: string;
  previewUrl: string;
  status: "uploading" | "ready";
  uploaded?: UploadedChatImage;
};

type VoiceState = "idle" | "recording" | "transcribing";
const IDLE_VOICE_BARS = [0.22, 0.34, 0.28, 0.38, 0.24];

function formatVoiceClock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

type Props = { profile: Profile };

export function CoachPage({ profile }: Props) {
  const navigate = useNavigate();
  const location = useLocation();
  const params = useParams();
  const reviewSessionId = params.sessionId ? Number(params.sessionId) : undefined;
  const qc = useQueryClient();
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [stagedImages, setStagedImages] = useState<StagedChatImage[]>([]);
  const [previewImageUrl, setPreviewImageUrl] = useState<string | null>(null);
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [voiceSec, setVoiceSec] = useState(0);
  const [voiceBars, setVoiceBars] = useState<number[]>(IDLE_VOICE_BARS);
  const stagedRef = useRef<StagedChatImage[]>([]);
  const cancelledUploadIdsRef = useRef<Set<string>>(new Set());
  const unmountedRef = useRef(false);
  const recorderRef = useRef<VoiceRecorder | null>(null);
  const voiceTimerRef = useRef<number | null>(null);
  const voiceSeqRef = useRef(0);
  const voiceStartingRef = useRef(false);
  const asrAbortRef = useRef<AbortController | null>(null);
  stagedRef.current = stagedImages;

  function stopVoiceTimer() {
    if (voiceTimerRef.current != null) {
      window.clearInterval(voiceTimerRef.current);
      voiceTimerRef.current = null;
    }
  }

  function abortAsrRequest() {
    if (asrAbortRef.current) {
      asrAbortRef.current.abort();
      asrAbortRef.current = null;
    }
  }

  function cancelVoiceRecording() {
    voiceSeqRef.current += 1;
    voiceStartingRef.current = false;
    stopVoiceTimer();
    abortAsrRequest();
    if (recorderRef.current) {
      recorderRef.current.cancel();
      recorderRef.current = null;
    }
    setVoiceState("idle");
    setVoiceSec(0);
    setVoiceBars(IDLE_VOICE_BARS);
  }

  async function finishVoiceRecording(autoReason?: string) {
    const rec = recorderRef.current;
    if (!rec) return;
    recorderRef.current = null;
    stopVoiceTimer();
    const seq = ++voiceSeqRef.current;
    setVoiceState("transcribing");
    setVoiceBars(IDLE_VOICE_BARS);
    if (autoReason) {
      toast.info(autoReason);
    }
    const asrAbort = new AbortController();
    asrAbortRef.current = asrAbort;
    try {
      const recorded = await rec.stop();
      const res = await transcribeVoiceAudio(recorded.blob, { signal: asrAbort.signal });
      if (unmountedRef.current || voiceSeqRef.current !== seq) return;
      const recognized = (res.text || "").trim();
      if (!recognized) {
        toast.info("没听清，请靠近麦克风再试一次");
        return;
      }
      setInputVal((prev) => {
        const base = prev.trimEnd();
        if (!base) return recognized;
        const sep = /[，。！？,.!?\s]$/.test(base) ? "" : " ";
        return `${base}${sep}${recognized}`;
      });
      void hapticLight();
      window.requestAnimationFrame(() => {
        const el = inputRef.current;
        if (el) {
          el.focus();
          const len = el.value.length;
          el.setSelectionRange(len, len);
        }
      });
    } catch (e) {
      if (unmountedRef.current || voiceSeqRef.current !== seq) return;
      if (e instanceof DOMException && e.name === "AbortError") return;
      if (e instanceof Error && /abort|取消/i.test(e.message)) return;
      toast.err(feedbackError(e));
    } finally {
      if (asrAbortRef.current === asrAbort) {
        asrAbortRef.current = null;
      }
      if (!unmountedRef.current && voiceSeqRef.current === seq) {
        setVoiceState("idle");
        setVoiceSec(0);
      }
    }
  }

  async function startVoiceRecording() {
    if (busy || pending?.status === "error" || voiceState !== "idle" || voiceStartingRef.current) {
      return;
    }
    voiceStartingRef.current = true;
    const seq = ++voiceSeqRef.current;
    const rec = new VoiceRecorder();
    recorderRef.current = rec;
    try {
      await rec.start((bars) => {
        if (!unmountedRef.current && voiceSeqRef.current === seq) {
          setVoiceBars(bars);
        }
      });
      if (unmountedRef.current || voiceSeqRef.current !== seq) {
        rec.cancel();
        if (recorderRef.current === rec) recorderRef.current = null;
        return;
      }
      setVoiceSec(0);
      setVoiceState("recording");
      void hapticLight();
      const startedAt = Date.now();
      stopVoiceTimer();
      voiceTimerRef.current = window.setInterval(() => {
        const elapsed = Math.floor((Date.now() - startedAt) / 1000);
        setVoiceSec(elapsed);
        if (elapsed >= VOICE_MAX_SEC) {
          void finishVoiceRecording(`已达 ${VOICE_MAX_SEC} 秒上限，正在转文字…`);
        }
      }, 250);
    } catch (e) {
      rec.cancel();
      if (recorderRef.current === rec) recorderRef.current = null;
      if (!unmountedRef.current && voiceSeqRef.current === seq) {
        const msg = e instanceof Error ? e.message : "";
        if (!/录音已取消/.test(msg)) {
          toast.err(feedbackError(e));
        }
      }
    } finally {
      voiceStartingRef.current = false;
    }
  }

  function revokeStagedPreviews(items: StagedChatImage[]) {
    for (const item of items) {
      if (item.previewUrl.startsWith("blob:")) {
        URL.revokeObjectURL(item.previewUrl);
      }
    }
  }

  function clearAllStagedImages(opts?: { keepBlobUrls?: boolean }) {
    for (const item of stagedRef.current) {
      if (item.status === "uploading") {
        cancelledUploadIdsRef.current.add(item.localId);
      }
    }
    if (!opts?.keepBlobUrls) {
      revokeStagedPreviews(stagedRef.current);
    }
    setStagedImages([]);
  }

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      voiceSeqRef.current += 1;
      voiceStartingRef.current = false;
      stopVoiceTimer();
      abortAsrRequest();
      if (recorderRef.current) {
        recorderRef.current.cancel();
        recorderRef.current = null;
      }
      for (const item of stagedRef.current) {
        if (item.status === "uploading") {
          cancelledUploadIdsRef.current.add(item.localId);
        }
      }
      revokeStagedPreviews(stagedRef.current);
    };
  }, []);

  useEffect(() => {
    if (!previewImageUrl) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPreviewImageUrl(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previewImageUrl]);
  const { data: todaySession } = useQuery({
    queryKey: ["training-today"],
    queryFn: () => api<TrainingSession | null>("/api/training/today"),
  });
  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<{ id: number }>("/api/auth/me"),
  });
  const { data: historySessions = [] } = useQuery({
    queryKey: ["training-sessions", "coach-20"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=20&exclude_rest=true"),
  });
  const todayDoneCount = historySessions.filter((s) => {
    const today = toDateKey(new Date());
    return (
      s.status === "done" &&
      s.source !== "rest" &&
      String(s.session_date || "").slice(0, 10) === today
    );
  }).length;
  const convQueryKey = useMemo(
    () =>
      reviewSessionId
        ? (["chat-review", me?.id, reviewSessionId] as const)
        : (["chat-conversation", me?.id] as const),
    [me?.id, reviewSessionId],
  );
  const { data: conversation, isLoading: conversationLoading } = useQuery({
    queryKey: [...convQueryKey],
    queryFn: () =>
      reviewSessionId
        ? api<ConversationState>("/api/chat/conversation", {
            method: "POST",
            body: JSON.stringify({ mode: "review_session", session_id: reviewSessionId }),
          })
        : api<ConversationState>("/api/chat/conversation?mode=coach"),
    enabled: me?.id != null && (!reviewSessionId || Number.isFinite(reviewSessionId)),
  });
  const todayStatus: "none" | "active" | "done" = !todaySession
    ? "none"
    : todaySession.status === "done"
      ? "done"
      : todaySession.status === "active"
        ? "active"
        : "none";

  const actions = buildActions(profile.injuries || []);
  const primaryActions = actions.filter((item) => item.tier === "primary");
  const secondaryActions = actions.filter((item) => item.tier === "secondary");
  const promptChips = primaryActions;
  const [inputVal, setInputVal] = useState("");
  const [mealInputHint, setMealInputHint] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [thinkingTick, setThinkingTick] = useState(0);
  const convIdRef = useRef<string | null>(null);
  const syncedSigRef = useRef<string>("");

  const scopeKey =
    me?.id != null
      ? reviewSessionId
        ? reviewScopeKey(me.id, reviewSessionId)
        : coachScopeKey(me.id)
      : null;
  const pending = useChatPendingStore((s) => (scopeKey ? s.byScope[scopeKey] : undefined));
  const busy = pending?.status === "pending";
  const sendPending = useChatPendingStore((s) => s.send);
  const retryPending = useChatPendingStore((s) => s.retry);
  const clearError = useChatPendingStore((s) => s.clearError);
  const clearScope = useChatPendingStore((s) => s.clearScope);

  // 换账号 / 深聊切换后必须重新灌库，不能沿用上一会话的 hydrated 气泡或待发图/录音
  useEffect(() => {
    convIdRef.current = null;
    syncedSigRef.current = "";
    setMessages([]);
    setHydrated(false);
    cancelVoiceRecording();
    clearAllStagedImages();
    setPreviewImageUrl(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.id, reviewSessionId]);

  useEffect(() => {
    if (!conversation) return;
    const rows = conversation.messages || [];
    const lastId = rows.length ? rows[rows.length - 1].id : "";
    // 条数/lastId 不变时，卡片 status 也可能已从 draft→expired/confirmed，必须纳入签名
    const statusSig = rows
      .map((row) => {
        const cardSt = row.card?.status || "";
        const savedPreset = row.card?.meta?.saved_preset ? "1" : "0";
        const logged = row.card?.meta?.logged ? "1" : "0";
        const companions = Array.isArray(row.card?.meta?.companion_cards)
          ? (row.card?.meta?.companion_cards as Array<{ status?: string; card_type?: string }>)
          : [];
        const pc =
          row.card?.card_type === "profile_confirm"
            ? row.card.status || ""
            : companions.find((c) => c?.card_type === "profile_confirm")?.status || "";
        return `${row.id}:${cardSt}:${pc}:${savedPreset}:${logged}`;
      })
      .join(",");
    const sig = `${conversation.conversation_id}|${rows.length}|${lastId}|${statusSig}`;
    if (hydrated && convIdRef.current === conversation.conversation_id && syncedSigRef.current === sig) {
      return;
    }
    convIdRef.current = conversation.conversation_id;
    syncedSigRef.current = sig;
    setMessages(fromApiMessages(rows));
    setHydrated(true);
  }, [conversation, hydrated]);

  // 切回前台时兜底刷新会话，避免多张草稿 status 滞后
  useEffect(() => {
    const refreshIfIdle = () => {
      if (document.visibilityState && document.visibilityState !== "visible") return;
      if (pending?.status === "pending") return;
      void qc.invalidateQueries({ queryKey: convQueryKey });
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") refreshIfIdle();
    };
    window.addEventListener("focus", refreshIfIdle);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("focus", refreshIfIdle);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [qc, convQueryKey, pending?.status]);

  // 思考秒数：基于 store.startedAt 续算，切 Tab 回来不归零
  useEffect(() => {
    if (pending?.status !== "pending") return;
    const id = window.setInterval(() => setThinkingTick((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, [pending?.status, pending?.requestId]);

  const thinkingElapsedSec =
    pending?.status === "pending"
      ? Math.max(0, Math.floor((Date.now() - pending.startedAt) / 1000))
      : 0;
  const thinkingStep =
    pending?.streamStage ||
    THINKING_STEPS[Math.floor(thinkingElapsedSec / 1.2) % THINKING_STEPS.length];
  void thinkingTick; // 驱动重渲染

  const displayMessages: ChatMessage[] = (() => {
    if (!pending) return messages;
    const last = messages[messages.length - 1];
    const alreadyHasUser =
      last?.role === "user" &&
      last.text.trim() === pending.userText.trim() &&
      (last.attachments?.length ?? 0) === (pending.imageUrls?.length ?? 0);
    const overlay: ChatMessage[] = [];
    if (!alreadyHasUser) {
      const showPendingImages =
        pending.errorCode !== "content_blocked" && Boolean(pending.imageUrls?.length);
      const pendingDisplayUrls =
        pending.localPreviewUrls && pending.localPreviewUrls.length === pending.imageUrls?.length
          ? pending.localPreviewUrls
          : pending.imageUrls;
      overlay.push({
        id: `pending-user-${pending.requestId}`,
        role: "user",
        text: pending.userText,
        attachments:
          showPendingImages && pendingDisplayUrls
            ? pendingDisplayUrls.map((url) => ({ url }))
            : undefined,
        createdAt: pending.startedAt,
      });
    }
    if (pending.status === "pending") {
      overlay.push({
        id: `pending-thinking-${pending.requestId}`,
        role: "thinking",
        step: thinkingStep,
        elapsedSec: thinkingElapsedSec,
        streamText: pending.streamText || undefined,
      });
    } else if (pending.status === "error") {
      overlay.push({
        id: `pending-error-${pending.requestId}`,
        role: "assistant",
        text: pending.errorText || "发送失败，请稍后重试",
        createdAt: Date.now(),
      });
    }
    return overlay.length ? [...messages, ...overlay] : messages;
  })();

  const prevMsgCountRef = useRef(0);
  const streamTextLen = pending?.status === "pending" ? (pending.streamText?.length ?? 0) : 0;
  useEffect(() => {
    const count = displayMessages.length;
    if (count !== prevMsgCountRef.current || busy || pending?.status === "error" || streamTextLen > 0) {
      prevMsgCountRef.current = count;
      scrollRef.current?.scrollIntoView({ behavior: streamTextLen > 0 ? "auto" : "smooth" });
    }
  }, [displayMessages.length, busy, pending?.status, streamTextLen]);

  // 今日页胶囊带话术进来：普通前缀自动发送；__INPUT__: 只填入输入框不自动发送
  useEffect(() => {
    if (!hydrated || busy || pending?.status === "error") return;
    let raw = "";
    try {
      raw = sessionStorage.getItem("coach_prefill") || "";
      if (raw) sessionStorage.removeItem("coach_prefill");
    } catch {
      return;
    }
    if (!raw.trim()) return;
    if (raw.startsWith("__INPUT__:")) {
      setInputVal(raw.slice("__INPUT__:".length));
      return;
    }
    void handleSend(raw);
    // 只在会话灌完后消费一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated]);

  function flash(message: string) {
    toast.info(message);
  }

  function pickLatestDraft(): ChatDraftSnapshot {
    const lastDraftMsg = [...messages]
      .reverse()
      .find(
        (m): m is Extract<ChatMessage, { role: "assistant" }> =>
          m.role === "assistant" &&
          m.card?.card_type === "training_draft" &&
          Boolean(m.card?.items?.length),
      );
    const latestDraft =
      lastDraftMsg &&
      !isDraftLocked(lastDraftMsg.card?.status) &&
      !(
        Number(lastDraftMsg.card?.meta?.target_date_offset || 0) !== 1 &&
        cardMatchesToday(lastDraftMsg.card!, todaySession)
      )
        ? lastDraftMsg
        : undefined;
    return {
      title: latestDraft?.card?.title ?? null,
      items:
        latestDraft?.card?.items.map((it) => ({
          title: it.title,
          selected: true,
          meta: it.meta,
        })) ?? [],
    };
  }

  function removeStagedImage(localId: string) {
    cancelledUploadIdsRef.current.add(localId);
    setStagedImages((prev) => {
      const target = prev.find((it) => it.localId === localId);
      if (target) {
        if (previewImageUrl && previewImageUrl === target.previewUrl) {
          setPreviewImageUrl(null);
        }
        revokeStagedPreviews([target]);
      }
      return prev.filter((it) => it.localId !== localId);
    });
  }

  async function handlePickImages(files: FileList | null) {
    if (!files || !files.length) return;
    const picked = Array.from(files);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
    const validFiles: File[] = [];
    for (const f of picked) {
      if (isVideoFile(f)) {
        toast.err("对话区仅支持发照片，分析动作视频请前往「训练 → 动作分析」");
        continue;
      }
      validFiles.push(f);
    }
    if (!validFiles.length) return;

    const remaining = VISION_MAX_IMAGES - stagedRef.current.length;
    if (remaining <= 0) {
      toast.info(`单次最多发送 ${VISION_MAX_IMAGES} 张照片`);
      return;
    }
    const batch = validFiles.slice(0, remaining);
    if (validFiles.length > remaining) {
      toast.info(`最多保留前 ${VISION_MAX_IMAGES} 张照片`);
    }

    const placeholders: Array<{ file: File; item: StagedChatImage }> = batch.map((file, idx) => ({
      file,
      item: {
        localId: `img-${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 7)}`,
        previewUrl: URL.createObjectURL(file),
        status: "uploading",
      },
    }));

    setStagedImages((prev) =>
      [...prev, ...placeholders.map((p) => p.item)].slice(0, VISION_MAX_IMAGES),
    );

    await Promise.all(
      placeholders.map(async ({ file, item }) => {
        try {
          const uploaded = await uploadCompressedChatImages([file]);
          const first = uploaded[0];
          if (unmountedRef.current || cancelledUploadIdsRef.current.has(item.localId)) {
            cancelledUploadIdsRef.current.delete(item.localId);
            revokeStagedPreviews([item]);
            return;
          }
          if (!first) {
            throw new Error("照片上传失败，请重试");
          }
          // 提前预热服务端 URL 到浏览器缓存，发送完成切回服务端消息时零闪烁
          const remoteUrl = resolveMediaUrl(first.url) || first.url;
          if (remoteUrl) {
            const preload = new Image();
            preload.src = remoteUrl;
          }
          setStagedImages((prev) =>
            prev.map((row) =>
              row.localId === item.localId
                ? { ...row, status: "ready", uploaded: first }
                : row,
            ),
          );
        } catch (e) {
          if (unmountedRef.current || cancelledUploadIdsRef.current.has(item.localId)) {
            cancelledUploadIdsRef.current.delete(item.localId);
            return;
          }
          setStagedImages((prev) => {
            const target = prev.find((row) => row.localId === item.localId);
            if (target) revokeStagedPreviews([target]);
            return prev.filter((row) => row.localId !== item.localId);
          });
          toast.err(feedbackError(e));
        }
      }),
    );
  }

  async function handleSend(textToSend?: string) {
    const text = (textToSend ?? inputVal).trim();
    const isManual = textToSend === undefined;
    const uploadingNow = isManual && stagedImages.some((it) => it.status === "uploading");
    const readyStaged = isManual
      ? stagedImages.filter(
          (it): it is StagedChatImage & { uploaded: UploadedChatImage } =>
            it.status === "ready" && Boolean(it.uploaded),
        )
      : [];
    const activeCid = convIdRef.current || conversation?.conversation_id || undefined;
    if ((!text && !readyStaged.length) || busy || uploadingNow || !me?.id || !scopeKey) return;
    if (reviewSessionId && !activeCid) return;
    if (pending?.status === "error") {
      clearScope(scopeKey);
    }
    if (voiceState !== "idle") {
      cancelVoiceRecording();
    }

    setPreviewImageUrl(null);
    setInputVal("");
    const localPreviewUrls = readyStaged.map((it) => it.previewUrl);
    if (isManual && readyStaged.length) {
      // 保留本地 blob URL 交给 chatPending 托管生命周期，发出瞬间 0ms 显示
      clearAllStagedImages({ keepBlobUrls: true });
    }
    await sendPending({
      scopeKey,
      userId: me.id,
      userText: text,
      imageKeys: readyStaged.length ? readyStaged.map((it) => it.uploaded.image_key) : undefined,
      imageUrls: readyStaged.length ? readyStaged.map((it) => it.uploaded.url) : undefined,
      localPreviewUrls: localPreviewUrls.length ? localPreviewUrls : undefined,
      draft: pickLatestDraft(),
      conversationId: activeCid,
      reviewSessionId: reviewSessionId,
    });
  }

  function handleRetry() {
    if (!scopeKey || !pending || pending.status !== "error") return;
    void retryPending(scopeKey);
  }

  function handleClearError() {
    if (!scopeKey) return;
    clearError(scopeKey);
  }

  function handleCardChange(msgId: string, updatedCard: CardBlock) {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === msgId && m.role === "assistant" ? { ...m, card: updatedCard } : m,
      ),
    );
  }

  function handleAdopted(
    session: TrainingSession,
    confirmedCard: CardBlock,
    msgId: string,
    turnId?: number | null,
  ) {
    const expireDraft = (card: CardBlock): CardBlock => ({
      ...card,
      status: "expired",
      actions: [],
      meta: { ...(card.meta || {}), expired_reason: "superseded" },
    });

    setMessages((prev) => {
      const targetIdx = prev.findIndex((m) => m.id === msgId);
      return prev.map((m, idx) => {
        if (m.id === msgId && m.role === "assistant") {
          return { ...m, card: confirmedCard };
        }
        if (
          (targetIdx === -1 || idx < targetIdx) &&
          m.role === "assistant" &&
          m.card?.card_type === "training_draft" &&
          !isDraftLocked(m.card.status)
        ) {
          return { ...m, card: expireDraft(m.card) };
        }
        return m;
      });
    });
    const id = turnIdOf(msgId, turnId);
    qc.setQueryData<ConversationState>(convQueryKey, (prev) => {
      if (!prev) return prev;
      const targetIdx = prev.messages.findIndex(
        (row) => row.id === msgId || (id != null && row.turn_id === id),
      );
      return {
        ...prev,
        messages: prev.messages.map((row, idx) => {
          if (row.id === msgId || (id != null && row.turn_id === id)) {
            return { ...row, card: confirmedCard };
          }
          if (
            (targetIdx === -1 || idx < targetIdx) &&
            row.card?.card_type === "training_draft" &&
            !isDraftLocked(row.card.status)
          ) {
            return { ...row, card: expireDraft(row.card) };
          }
          return row;
        }),
      };
    });
    if (id) {
      void api(`/api/chat/turns/${id}/adopted`, {
        method: "POST",
        body: JSON.stringify({
          session_id: session.id,
          adopted_for_tomorrow: Boolean(confirmedCard.meta?.adopted_for_tomorrow),
        }),
      }).catch(() => undefined);
    }
    void qc.invalidateQueries({ queryKey: ["training-today"] });
    void qc.invalidateQueries({ queryKey: ["training-tomorrow"] });
    void qc.invalidateQueries({ queryKey: ["training-sessions"] });
    void qc.invalidateQueries({ queryKey: ["training-dashboard"] });
    void qc.invalidateQueries({ queryKey: ["exercises"] });
    if (confirmedCard.meta?.adopted_for_tomorrow) {
      toast.ok("已设为明日待练，明天打开「今日」即可开练");
      return;
    }
    navigate("/");
  }

  function handleMealCardConfirmed(msgId: string, nextCard: CardBlock, turnId?: number | null) {
    const expireMealDraft = (card: CardBlock): CardBlock => ({
      ...card,
      status: "expired",
      actions: [],
      meta: { ...(card.meta || {}), expired_reason: "superseded" },
    });
    const isLoggingMealDraft =
      nextCard.card_type === "meal_draft" && nextCard.status === "confirmed";

    setMessages((prev) => {
      const targetIdx = prev.findIndex((m) => m.id === msgId);
      return prev.map((m, idx) => {
        if (m.id === msgId && m.role === "assistant") {
          return { ...m, card: nextCard };
        }
        if (
          isLoggingMealDraft &&
          (targetIdx === -1 || idx < targetIdx) &&
          m.role === "assistant" &&
          m.card?.card_type === "meal_draft" &&
          !isDraftLocked(m.card.status)
        ) {
          return { ...m, card: expireMealDraft(m.card) };
        }
        return m;
      });
    });

    const id = turnIdOf(msgId, turnId);
    qc.setQueryData<ConversationState>(convQueryKey, (prev) => {
      if (!prev) return prev;
      const targetIdx = prev.messages.findIndex(
        (row) => row.id === msgId || (id != null && row.turn_id === id),
      );
      return {
        ...prev,
        messages: prev.messages.map((row, idx) => {
          if (row.id === msgId || (id != null && row.turn_id === id)) {
            return { ...row, card: nextCard };
          }
          if (
            isLoggingMealDraft &&
            (targetIdx === -1 || idx < targetIdx) &&
            row.card?.card_type === "meal_draft" &&
            !isDraftLocked(row.card.status)
          ) {
            return { ...row, card: expireMealDraft(row.card) };
          }
          return row;
        }),
      };
    });
  }

  function leaveReview() {
    const from = (location.state as { from?: string } | null)?.from;
    goBackOr(navigate, from || "/training");
  }

  async function startNewChat() {
    if (busy) return;
    if (scopeKey) {
      clearScope(scopeKey);
    }
    cancelVoiceRecording();
    clearAllStagedImages();
    setPreviewImageUrl(null);
    try {
      const next = await resetCoachChat();
      convIdRef.current = next.conversation_id;
      setMessages(fromApiMessages(next.messages || []));
      setHydrated(true);
      void qc.setQueryData(["chat-conversation", me?.id], next);
    } catch (e) {
      toast.err(`无法开始新对话：${feedbackError(e)}`);
    }
  }

  function runAction(action: CoachAction) {
    if (busy || pending?.status === "error") return;
    if (action.kind === "prompt") {
      setMealInputHint(false);
      void handleSend(action.prompt);
      return;
    }
    if (action.kind === "focus_meal") {
      setMealInputHint(true);
      inputRef.current?.focus();
      flash("点左下角相机拍餐食，或直接打字/语音说吃了什么");
      return;
    }
    if (action.kind === "nav") {
      navigate(action.to);
      return;
    }
    flash("即将上线");
  }

  const isReviewMode =
    conversation?.mode === "review_session" && Boolean(conversation?.context_session);
  const reviewSession = conversation?.context_session ?? null;
  const reviewPrompts = conversation?.suggested_prompts ?? [];
  const showThread = hydrated && displayMessages.length > 0;
  const showWelcome =
    hydrated && displayMessages.length === 0 && !conversationLoading && !pending;

  const bottomChips = promptChips;
  const showBottomChips = isReviewMode || !showWelcome;
  const uploadingImages = stagedImages.some((it) => it.status === "uploading");
  const hasReadyImages = stagedImages.some((it) => it.status === "ready");
  const hasTextInput = Boolean(inputVal.trim());
  const hasDraftContent = hasTextInput || stagedImages.length > 0;
  const canSend =
    (hasTextInput || hasReadyImages) &&
    !busy &&
    !uploadingImages &&
    voiceState === "idle" &&
    pending?.status !== "error";

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 96)}px`;
  }, [inputVal]);

  return (
    <div className="flex h-full min-h-0 flex-col px-page pb-2 pt-3">
      <header className="flex shrink-0 items-center justify-between pb-2">
        {reviewSessionId ? (
          <div className="flex items-center gap-2">
            <BackButton variant="glass" onClick={leaveReview} />
            <h1 className="font-display text-lg font-bold tracking-tight text-[var(--text-primary)]">
              复盘深聊
            </h1>
          </div>
        ) : (
          <div className="flex min-w-0 items-center gap-2">
            <CoachMark />
            <div className="min-w-0">
              <h1 className="font-display text-title font-semibold tracking-tight text-[var(--text-primary)]">{COACH_NAME}</h1>
              <p className="mt-0.5 truncate text-micro text-[var(--text-secondary)]">
                {profile.goal} · {profile.experience} · 每周 {profile.days_per_week} 练
              </p>
            </div>
          </div>
        )}
        {!reviewSessionId && (
          <button
            type="button"
            disabled={busy || (!showThread && !conversationLoading)}
            onClick={() => void startNewChat()}
            aria-label="新对话"
            title="新对话"
            className="pressable smoked-glass grid h-9 w-9 shrink-0 place-items-center rounded-full text-[var(--text-primary)] disabled:opacity-40"
          >
            <RefreshCw className="h-4 w-4" strokeWidth={1.75} />
          </button>
        )}
      </header>

      {isReviewMode && reviewSession && (
        <div className="smoked-glass mb-2 flex shrink-0 items-center justify-between gap-2 rounded-xl px-3 py-2">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-extrabold text-[var(--accent-primary)]">
                复盘深聊
              </span>
              <span className="truncate text-[12px] font-bold text-[var(--text-primary)]">
                {reviewSession.session_date.slice(5)} · {reviewSession.split_label || "训练"}
              </span>
              <span className="shrink-0 text-[11px] text-[var(--text-secondary)]">
                {reviewSession.done_sets}/{reviewSession.total_sets}组
              </span>
            </div>
            {reviewSession.headline ? (
              <p className="mt-0.5 truncate text-[11px] text-[var(--text-secondary)]">{reviewSession.headline}</p>
            ) : null}
          </div>
          {!reviewSessionId && (
            <button
              type="button"
              disabled={busy}
              onClick={leaveReview}
              className="pressable shrink-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-[11px] font-bold text-[var(--text-secondary)] disabled:opacity-50"
            >
              返回
            </button>
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain py-3">
          {conversationLoading && !hydrated && (
            <p className="text-center text-meta text-[var(--text-secondary)]">加载对话…</p>
          )}

          {showWelcome && isReviewMode && reviewSession && (
            <div className="rise-in space-y-3">
              <div className="smoked-glass rounded-xl p-3.5">
                <p className="text-[13px] font-bold text-[var(--text-primary)]">
                  我已调出你 {reviewSession.session_date.slice(5)} 这场「{reviewSession.split_label || "训练"}」的逐组记录。
                </p>
                <p className="mt-1 text-[12px] text-[var(--text-secondary)]">
                  想聊哪组掉力、备注体感还是下次调整？点下面胶囊或直接打字问我。
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {reviewPrompts.map((p) => (
                    <button
                      key={p.label}
                      type="button"
                      disabled={busy}
                      onClick={() => void handleSend(p.prompt)}
                      className="pressable rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-[12px] font-semibold text-[var(--text-primary)]"
                    >
                      {p.label}
                    </button>
                  ))}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void handleSend(
                        `按这场「${reviewSession.split_label || "训练"}」的表现和问题，直接帮我排下一场训练`,
                      )
                    }
                    className="pressable rounded-full bg-[var(--accent-soft)] px-3 py-1.5 text-[12px] font-bold text-[var(--accent-primary)]"
                  >
                    按这场排下一练 ›
                  </button>
                </div>
              </div>
            </div>
          )}

          {showWelcome && !isReviewMode && (
            <div className="rise-in">
              <div className="px-3 py-2 text-center">
                <p className="font-display text-title font-semibold leading-snug text-[var(--text-primary)]">
                  我是{COACH_NAME}，今天怎么安排？
                </p>
                <p className="mt-2 text-micro leading-relaxed text-[var(--text-secondary)]">
                  排课改稿、记餐配餐或拍照估热量，直接说就行
                </p>
              </div>

              <div className="mt-3 grid grid-cols-2 gap-2">
                {primaryActions.map((action) => (
                  <button
                    key={action.id}
                    type="button"
                    disabled={busy}
                    onClick={() => runAction(action)}
                    className="pressable smoked-glass rounded-xl px-3 py-3 text-left"
                  >
                    <span className="grid h-8 w-8 place-items-center text-[var(--accent-primary)]">
                      {action.icon}
                    </span>
                    <span className="mt-2 block text-meta font-semibold text-[var(--text-primary)]">{action.title}</span>
                    <span className="mt-0.5 block truncate text-micro text-[var(--text-secondary)]">{action.sub}</span>
                  </button>
                ))}
              </div>

              <div className="mt-2 grid grid-cols-4 gap-1.5">
                {secondaryActions.map((action) => (
                  <button
                    key={action.id}
                    type="button"
                    disabled={busy}
                    onClick={() => runAction(action)}
                    className={`pressable smoked-glass rounded-xl px-1.5 py-2.5 text-center ${
                      action.kind === "soon" ? "opacity-50" : ""
                    }`}
                  >
                    <span className="mx-auto grid h-7 w-7 place-items-center text-[var(--accent-primary)]">
                      {action.icon}
                    </span>
                    <span className="mt-1 block text-micro font-semibold text-[var(--text-primary)]">{action.title}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {(() => {
            let lastDraftIdx = -1;
            let lastMealDraftIdx = -1;
            displayMessages.forEach((row, i) => {
              if (row.role === "assistant" && row.card?.card_type === "training_draft") {
                lastDraftIdx = i;
              }
              if (row.role === "assistant" && row.card?.card_type === "meal_draft") {
                lastMealDraftIdx = i;
              }
            });
            const supersedeDraft = (card: CardBlock): CardBlock => ({
              ...card,
              status: "expired",
              actions: [],
              meta: { ...(card.meta || {}), expired_reason: "superseded" },
            });
            return displayMessages.map((m, msgIdx) => {
            if (m.role === "user") {
              const atts = m.attachments?.filter((a) => Boolean(a.url)) ?? [];
              return (
                <div key={m.id} className="flex flex-col items-end gap-1.5 rise-in">
                  {atts.length > 0 && (
                    <div
                      className={`grid gap-1.5 ${
                        atts.length === 1
                          ? "w-[180px] grid-cols-1"
                          : atts.length === 2
                            ? "grid-cols-2"
                            : "grid-cols-3"
                      }`}
                    >
                      {atts.map((att, idx) => {
                        const resolved = resolveMediaUrl(att.url) || att.url;
                        return (
                          <button
                            key={`${m.id}-img-${idx}`}
                            type="button"
                            onClick={() => setPreviewImageUrl(resolved)}
                            className={`pressable overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] ${
                              atts.length === 1 ? "h-44 w-[180px]" : "h-24 w-24"
                            }`}
                          >
                            <img
                              src={resolved}
                              alt="上传的照片"
                              className="h-full w-full object-cover"
                            />
                          </button>
                        );
                      })}
                    </div>
                  )}
                  {m.text && (
                    <div className="smoked-glass max-w-[85%] whitespace-pre-wrap rounded-[20px] rounded-tr-[6px] px-4 py-2.5 text-meta font-medium leading-relaxed text-[var(--text-primary)]">
                      {m.text}
                    </div>
                  )}
                </div>
              );
            }

            if (m.role === "thinking") {
              if (m.streamText) {
                return (
                  <div key={m.id} className="flex gap-2.5 rise-in">
                    <CoachMark />
                    <div className="min-w-0 flex-1 py-0.5">
                      <ChatRichText text={m.streamText} />
                      <span
                        className="ml-0.5 inline-block h-3.5 w-1.5 translate-y-[2px] animate-pulse rounded-[1px] bg-[var(--accent-primary)] opacity-80"
                        aria-hidden
                      />
                    </div>
                  </div>
                );
              }
              return (
                <div key={m.id} className="flex gap-2.5 rise-in">
                  <CoachMark />
                  <div className="min-w-0 flex-1 py-0.5">
                    <div className="flex items-center gap-2">
                      <span className="grid h-2 w-2 animate-pulse rounded-full bg-[var(--accent-primary)] opacity-80" />
                      <span className="text-meta font-semibold text-[var(--text-primary)]">{COACH_NAME}正在编排…</span>
                      <span className="text-micro text-[var(--text-secondary)]">({m.elapsedSec}s)</span>
                    </div>
                    <p className="mt-1 text-meta leading-relaxed text-[var(--text-secondary)]">{m.step}</p>
                  </div>
                </div>
              );
            }

            if (m.role === "assistant") {
              const isPendingError =
                pending?.status === "error" && m.id === `pending-error-${pending.requestId}`;
              const draftCard =
                m.card?.card_type === "training_draft"
                  ? msgIdx < lastDraftIdx && !isDraftLocked(m.card.status)
                    ? supersedeDraft(m.card)
                    : m.card
                  : undefined;
              const draftLocked = draftCard ? isDraftLocked(draftCard.status) : false;
              const mealDraftCard =
                m.card?.card_type === "meal_draft"
                  ? msgIdx < lastMealDraftIdx && !isDraftLocked(m.card.status)
                    ? supersedeDraft(m.card)
                    : m.card
                  : undefined;
              const mealPlanCard =
                m.card?.card_type === "meal_plan" ? m.card : undefined;
              return (
                <div key={m.id} className="flex flex-col gap-2 rise-in">
                  <div className="flex gap-2.5">
                    <CoachMark />
                    <div className="min-w-0 flex-1">
                      <div className="py-0.5">
                        {m.elapsedSec != null && (
                          <div className="mb-1 text-micro font-medium text-[var(--text-secondary)]">
                            {m.card?.card_type === "training_draft"
                              ? `已按画像排好 · ${m.elapsedSec}s`
                              : m.card?.card_type === "meal_draft"
                                ? `已整理记餐 · ${m.elapsedSec}s`
                                : m.card?.card_type === "meal_plan"
                                  ? `已配好餐单 · ${m.elapsedSec}s`
                                  : m.card?.card_type === "plan_recommend"
                                    ? `挑了可跟计划 · ${m.elapsedSec}s`
                                    : m.awaitingConfirm
                                      ? `先跟你确认 · ${m.elapsedSec}s`
                                      : `${m.elapsedSec}s`}
                          </div>
                        )}
                        <ChatRichText text={isPendingError ? `抱歉，定制失败：${m.text}` : m.text} />
                        {isPendingError && (
                          <div className="mt-3 flex flex-wrap gap-2">
                            {pending?.errorCode !== "content_blocked" && (
                              <button
                                type="button"
                                onClick={handleRetry}
                                className="pressable rounded-md bg-[var(--accent-primary)] px-3 py-1.5 text-micro font-bold text-[var(--accent-ink)]"
                              >
                                重新发送
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={handleClearError}
                              className="pressable rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-micro font-semibold text-[var(--text-secondary)]"
                            >
                              清除
                            </button>
                          </div>
                        )}
                        {m.profileConfirm && (
                          <ProfileConfirmCard
                            card={m.profileConfirm}
                            turnId={m.turnId}
                            onResolved={(next) => {
                              setMessages((prev) =>
                                prev.map((row) =>
                                  row.id === m.id && row.role === "assistant"
                                    ? { ...row, profileConfirm: next }
                                    : row,
                                ),
                              );
                            }}
                          />
                        )}
                      </div>

                      {(m.traceId != null || m.turnId != null) && (
                        <MessageFeedback traceId={m.traceId} turnId={m.turnId} />
                      )}

                      {/* 普通文字消息（clarify / 知识问答）的快捷胶囊仍挂在正文下方 */}
                      {!(
                        m.card?.card_type === "training_draft" ||
                        m.card?.card_type === "meal_draft" ||
                        m.card?.card_type === "meal_plan"
                      ) &&
                        m.suggestions &&
                        m.suggestions.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {m.suggestions.map((s) => (
                              <button
                                key={s.prompt}
                                type="button"
                                disabled={busy || pending?.status === "error"}
                                className="pressable rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1 text-micro font-semibold text-[var(--text-primary)]"
                                onClick={() => void handleSend(s.prompt)}
                              >
                                {s.label}
                              </button>
                            ))}
                          </div>
                        )}

                      {draftCard && (
                        <div className="mt-2.5">
                          <DraftCard
                            card={
                              draftLocked ||
                              Number(draftCard.meta?.target_date_offset || 0) === 1 ||
                              !cardMatchesToday(draftCard, todaySession)
                                ? draftCard
                                : { ...draftCard, status: "confirmed" }
                            }
                            todayStatus={todayStatus}
                            todayDoneCount={todayDoneCount}
                            onChange={(newCard) => handleCardChange(m.id, newCard)}
                            onAdopted={(session, confirmedCard) =>
                              handleAdopted(session, confirmedCard, m.id, m.turnId)
                            }
                          />
                          {/* 草稿下方挂微调胶囊；已采纳/锁定/被新草稿顶替后隐藏 */}
                          {!(
                            draftLocked ||
                            (Number(draftCard.meta?.target_date_offset || 0) !== 1 &&
                              cardMatchesToday(draftCard, todaySession))
                          ) &&
                            m.suggestions &&
                            m.suggestions.length > 0 && (
                              <div className="mt-2 flex flex-wrap gap-1.5">
                                {m.suggestions.map((s) => (
                                  <button
                                    key={s.prompt}
                                    type="button"
                                    disabled={busy || pending?.status === "error"}
                                    className="pressable rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1 text-micro font-semibold text-[var(--text-primary)]"
                                    onClick={() => void handleSend(s.prompt)}
                                  >
                                    {s.label}
                                  </button>
                                ))}
                              </div>
                            )}
                        </div>
                      )}

                      {m.card && m.card.card_type === "plan_recommend" && (
                        <div className="mt-2.5">
                          <PlanRecommendCard card={m.card} />
                        </div>
                      )}

                      {!(
                        draftCard &&
                        (draftLocked ||
                          (Number(draftCard.meta?.target_date_offset || 0) !== 1 &&
                            cardMatchesToday(draftCard, todaySession)))
                      ) &&
                        (m.companionCards || []).map((extra, idx) =>
                          extra.card_type === "plan_recommend" ? (
                            <div key={`${m.id}-extra-${idx}`} className="mt-2.5">
                              <PlanRecommendCard card={extra} />
                            </div>
                          ) : null,
                        )}

                      {m.card && m.card.card_type === "exercise_ref" && (
                        <ExerciseRefCards card={m.card} />
                      )}

                      {mealDraftCard && (
                        <div className="mt-2.5">
                          <MealDraftCard
                            card={mealDraftCard}
                            turnId={m.turnId}
                            onChange={(newCard) => handleCardChange(m.id, newCard)}
                            onConfirmed={(confirmedCard) =>
                              handleMealCardConfirmed(m.id, confirmedCard, m.turnId)
                            }
                          />
                        </div>
                      )}

                      {mealPlanCard && (
                        <div className="mt-2.5">
                          <MealPlanCard
                            card={mealPlanCard}
                            turnId={m.turnId}
                            onUpdated={(nextCard) =>
                              handleMealCardConfirmed(m.id, nextCard, m.turnId)
                            }
                          />
                        </div>
                      )}

                    </div>
                  </div>
                </div>
              );
            }

            return null;
          });
          })()}

          <div ref={scrollRef} />
        </div>

        <div
          className={[
            "relative shrink-0 bg-[var(--bg-canvas)] pt-3",
            !reviewSessionId ? "pb-[calc(84px+env(safe-area-inset-bottom))]" : "",
          ].join(" ")}
        >
          <div
            className="pointer-events-none absolute inset-x-0 -top-6 h-6 bg-gradient-to-t from-[var(--bg-canvas)] to-transparent"
            aria-hidden
          />
          {showBottomChips ? (
            <div className="no-scrollbar mb-2 flex gap-1.5 overflow-x-auto py-0.5 [&::-webkit-scrollbar]:hidden">
              {isReviewMode && reviewSession ? (
                <>
                  {reviewPrompts.map((p) => (
                    <button
                      key={`rev-${p.label}`}
                      type="button"
                      disabled={busy}
                      onClick={() => void handleSend(p.prompt)}
                      className="pressable shrink-0 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-micro font-semibold text-[var(--text-primary)]"
                    >
                      {p.label}
                    </button>
                  ))}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void handleSend(
                        `按这场「${reviewSession.split_label || "训练"}」的表现和问题，直接帮我排下一场训练`,
                      )
                    }
                    className="pressable shrink-0 rounded-full bg-[var(--accent-soft)] px-2.5 py-1.5 text-micro font-bold text-[var(--accent-primary)]"
                  >
                    按这场排下一练
                  </button>
                </>
              ) : (
                bottomChips.map((item) => (
                  <button
                    key={`chip-${item.id}`}
                    type="button"
                    disabled={busy}
                    onClick={() => runAction(item)}
                    className="pressable flex shrink-0 items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-micro font-semibold text-[var(--text-primary)]"
                  >
                    <span className="text-[var(--accent-primary)]">{item.icon}</span>
                    {item.title}
                  </button>
                ))
              )}
            </div>
          ) : null}

          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(e) => void handlePickImages(e.target.files)}
          />

          <div
            className={`smoked-glass transition-all ${
              stagedImages.length > 0 ? "rounded-[22px] p-2" : "rounded-[24px] px-2 py-1.5"
            }`}
          >
            {stagedImages.length > 0 && (
              <div className="mb-2 flex items-center gap-2 overflow-x-auto px-0.5 pt-0.5">
                {stagedImages.map((img, idx) => {
                  const previewSrc =
                    img.previewUrl ||
                    (img.uploaded ? resolveMediaUrl(img.uploaded.url) || img.uploaded.url : "");
                  const isUploading = img.status === "uploading";
                  return (
                    <div
                      key={img.localId}
                      className="relative h-14 w-14 shrink-0 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                    >
                      <button
                        type="button"
                        disabled={isUploading}
                        onClick={() => {
                          if (!isUploading && previewSrc) setPreviewImageUrl(previewSrc);
                        }}
                        aria-label={`预览待发照片 ${idx + 1}`}
                        className="block h-full w-full"
                      >
                        <img
                          src={previewSrc}
                          alt={`待发照片 ${idx + 1}`}
                          className={`h-full w-full object-cover transition-transform duration-200 ${
                            isUploading ? "scale-[1.03]" : ""
                          }`}
                        />
                      </button>
                      {isUploading && (
                        <div
                          className="pointer-events-none absolute inset-0 grid place-items-center bg-[var(--mask)] backdrop-blur-[2px]"
                          aria-label="照片上传中"
                        >
                          <Loader2 className="h-4 w-4 animate-spin text-white" strokeWidth={2.25} />
                        </div>
                      )}
                      <button
                        type="button"
                        aria-label="移除照片"
                        onClick={() => removeStagedImage(img.localId)}
                        className="pressable absolute right-0.5 top-0.5 z-10 grid h-5 w-5 place-items-center rounded-full bg-[var(--mask)] text-white"
                      >
                        <X className="h-3 w-3" strokeWidth={2.25} />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}

            {voiceState === "recording" ? (
              <div className="flex min-h-[36px] items-center gap-2">
                <button
                  type="button"
                  onClick={cancelVoiceRecording}
                  aria-label="取消录音"
                  title="取消录音"
                  className="pressable grid h-8 w-8 shrink-0 place-items-center rounded-full text-[var(--text-secondary)]"
                >
                  <X className="h-[18px] w-[18px]" strokeWidth={2} />
                </button>
                <div className="flex min-w-0 flex-1 items-center justify-center gap-2.5">
                  <span
                    className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-[var(--danger)]"
                    aria-hidden
                  />
                  <div className="flex h-5 items-center gap-[3px]" aria-hidden>
                    {voiceBars.map((level, idx) => (
                      <span
                        key={idx}
                        style={{ height: `${Math.round(4 + level * 14)}px` }}
                        className="w-[3px] rounded-full bg-[var(--accent-primary)] transition-[height] duration-75"
                      />
                    ))}
                  </div>
                  <span
                    className={`num text-micro font-semibold ${
                      voiceSec >= VOICE_MAX_SEC - 10
                        ? "text-[var(--danger)]"
                        : "text-[var(--text-secondary)]"
                    }`}
                  >
                    {voiceSec >= VOICE_MAX_SEC - 10
                      ? `剩 ${Math.max(1, VOICE_MAX_SEC - voiceSec)}s`
                      : formatVoiceClock(voiceSec)}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => void finishVoiceRecording()}
                  aria-label="完成录音并转文字"
                  title="完成并转文字"
                  className="pressable grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                >
                  <Check className="h-4 w-4" strokeWidth={2.5} />
                </button>
              </div>
            ) : voiceState === "transcribing" ? (
              <div className="flex min-h-[36px] items-center gap-2">
                <div className="h-8 w-8 shrink-0" aria-hidden />
                <div className="flex min-w-0 flex-1 items-center justify-center gap-2 text-meta font-medium text-[var(--text-secondary)]">
                  <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-primary)]" strokeWidth={2.25} />
                  <span>正在转文字…</span>
                </div>
                <button
                  type="button"
                  onClick={cancelVoiceRecording}
                  aria-label="取消识别"
                  title="取消识别"
                  className="pressable grid h-8 w-8 shrink-0 place-items-center rounded-full text-[var(--text-secondary)]"
                >
                  <X className="h-4 w-4" strokeWidth={2} />
                </button>
              </div>
            ) : (
              <div className="flex items-end gap-1.5">
                <button
                  type="button"
                  disabled={busy || pending?.status === "error" || stagedImages.length >= VISION_MAX_IMAGES}
                  onClick={() => fileInputRef.current?.click()}
                  aria-label="拍照或选图"
                  title={`拍照或选图（最多 ${VISION_MAX_IMAGES} 张）`}
                  className="pressable mb-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full text-[var(--text-secondary)] disabled:opacity-40"
                >
                  <Camera className="h-[18px] w-[18px]" strokeWidth={1.9} />
                </button>
                <textarea
                  ref={inputRef}
                  rows={1}
                  className="max-h-24 min-h-[32px] min-w-0 flex-1 resize-none bg-transparent px-1 py-1 text-[16px] leading-6 text-[var(--text-primary)] outline-none placeholder:text-[var(--text-secondary)]"
                  placeholder={
                    busy
                      ? `${COACH_NAME}正在生成中…`
                      : pending?.status === "error"
                        ? "先重发或清除失败消息"
                        : stagedImages.length > 0
                          ? "补充一句问题，或直接发送"
                          : mealInputHint
                            ? "拍张餐食照，或直接说你刚才吃了什么…"
                            : `问${COACH_NAME}，比如「练背」`
                  }
                  value={inputVal}
                  disabled={busy || pending?.status === "error"}
                  onChange={(e) => {
                    if (mealInputHint && !e.target.value) setMealInputHint(false);
                    setInputVal(e.target.value);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void handleSend();
                    }
                  }}
                />
                {!hasTextInput && (
                  <button
                    type="button"
                    disabled={busy || pending?.status === "error"}
                    onClick={() => void startVoiceRecording()}
                    aria-label="语音输入"
                    title="点击开始语音输入"
                    className="pressable mb-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full text-[var(--text-secondary)] disabled:opacity-40"
                  >
                    <Mic className="h-[18px] w-[18px]" strokeWidth={1.9} />
                  </button>
                )}
                {hasDraftContent && (
                  <button
                    type="button"
                    disabled={!canSend}
                    onClick={() => void handleSend()}
                    aria-label="发送"
                    className={`pressable mb-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full transition-colors ${
                      canSend
                        ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                        : "bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                    } disabled:opacity-60`}
                  >
                    {uploadingImages ? (
                      <Loader2 className="h-4 w-4 animate-spin" strokeWidth={2.25} />
                    ) : (
                      <ArrowUp className="h-4 w-4" strokeWidth={2.25} />
                    )}
                  </button>
                )}
              </div>
            )}
          </div>
          <p className="mt-1 text-center text-micro text-[var(--text-secondary)]">内容由 AI 生成 · 采纳前可改草稿</p>
        </div>
      </div>

      {previewImageUrl && (
        <div
          role="dialog"
          aria-label="照片预览"
          onClick={() => setPreviewImageUrl(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--mask)] p-4 backdrop-blur-sm"
        >
          <img
            src={previewImageUrl}
            alt="照片大图预览"
            className="max-h-[85vh] max-w-full rounded-2xl object-contain shadow-2xl"
          />
          <button
            type="button"
            aria-label="关闭预览"
            onClick={() => setPreviewImageUrl(null)}
            className="pressable absolute right-4 top-[max(16px,env(safe-area-inset-top))] grid h-9 w-9 place-items-center rounded-full bg-[var(--bg-elevated)] text-[var(--text-primary)]"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
      )}
    </div>
  );
}
