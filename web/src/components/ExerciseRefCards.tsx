import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { resolveMediaUrl } from "../lib/api";
import { LoopClip } from "./LoopClip";
import type { CardBlock } from "../types";

type Props = {
  card: CardBlock;
};

function isVideoUrl(url: string | null | undefined): url is string {
  return Boolean(url && /\.(mp4|webm|mov)(\?|$)/i.test(url));
}

function RefCardItem({
  item,
  onOpen,
}: {
  item: CardBlock["items"][number];
  onOpen: (exerciseId: string) => void;
}) {
  const exerciseId = String(item.meta?.exercise_id || "").trim();
  const hasVideo = Boolean(item.meta?.has_video);
  const demoUrl = (item.meta?.demo_url as string | null | undefined) || null;
  const highlightUrl = (item.meta?.highlight_url as string | null | undefined) || null;
  // 教练卡：带声教学优先；无教学再降级静音示范
  const preferHighlight = hasVideo && isVideoUrl(highlightUrl);
  const preferDemo = !preferHighlight && hasVideo && isVideoUrl(demoUrl);
  const coverUrl =
    (item.meta?.cover_url as string | null | undefined) ||
    (item.meta?.thumb_url as string | null | undefined) ||
    null;
  const staticThumb = isVideoUrl(coverUrl) ? null : coverUrl;

  const [aspectRatio, setAspectRatio] = useState<number | null>(null);
  const isPortrait = aspectRatio !== null && aspectRatio < 0.92;
  const videoUrl = preferHighlight ? highlightUrl! : preferDemo ? demoUrl! : null;
  const badgeLabel = preferHighlight ? "教学视频 · 有声" : "静音示范";

  if (videoUrl) {
    const mediaNode = preferHighlight ? (
      <video
        src={resolveMediaUrl(videoUrl)}
        poster={resolveMediaUrl(staticThumb) || undefined}
        className="relative z-10 h-full w-full object-contain"
        controls
        playsInline
        preload="metadata"
        onLoadedMetadata={(e) => {
          const el = e.currentTarget;
          if (el.videoWidth > 0 && el.videoHeight > 0) {
            setAspectRatio(el.videoWidth / el.videoHeight);
          }
        }}
      />
    ) : (
      <LoopClip
        src={videoUrl}
        poster={staticThumb || undefined}
        lazy
        onAspectRatio={setAspectRatio}
        className="relative z-10 h-full w-full object-contain"
      />
    );

    const blurBackdrop = staticThumb ? (
      <img
        src={resolveMediaUrl(staticThumb)}
        alt=""
        aria-hidden
        className="pointer-events-none absolute inset-0 h-full w-full scale-110 object-cover opacity-45 blur-xl"
      />
    ) : null;

    if (isPortrait) {
      return (
        <div className="flex overflow-hidden rounded-xl border border-line bg-elevated">
          <div
            className="relative w-[112px] shrink-0 aspect-[3/4] overflow-hidden bg-bg"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            {blurBackdrop}
            {mediaNode}
          </div>
          <button
            type="button"
            disabled={!exerciseId}
            onClick={() => {
              if (!exerciseId) return;
              onOpen(exerciseId);
            }}
            className="pressable flex min-w-0 flex-1 flex-col justify-between px-3.5 py-3 text-left disabled:opacity-50"
          >
            <div>
              <span className="inline-block rounded bg-tint px-1.5 py-0.5 text-[9.5px] font-bold text-accent-text">
                {badgeLabel}
              </span>
              <p className="mt-1.5 line-clamp-2 font-display text-sm font-bold leading-snug text-ink">
                {item.title}
              </p>
              <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-muted">
                {item.subtitle || "查看示范与要领"}
              </p>
            </div>
            <div className="mt-2 flex items-center justify-end">
              <span className="text-[11px] font-extrabold text-accent-text">查看详情 ›</span>
            </div>
          </button>
        </div>
      );
    }

    return (
      <div className="overflow-hidden rounded-xl border border-line bg-elevated">
        <div
          className="relative aspect-video max-h-[172px] w-full overflow-hidden bg-bg"
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => e.stopPropagation()}
        >
          {blurBackdrop}
          {mediaNode}
          <span className="pointer-events-none absolute bottom-2.5 left-2.5 z-20 rounded-md bg-black/60 px-1.5 py-0.5 text-[9px] font-bold text-white">
            {badgeLabel}
          </span>
        </div>
        <button
          type="button"
          disabled={!exerciseId}
          onClick={() => {
            if (!exerciseId) return;
            onOpen(exerciseId);
          }}
          className="pressable flex w-full items-center gap-3 px-3.5 py-3 text-left disabled:opacity-50"
        >
          <div className="min-w-0 flex-1">
            <p className="truncate font-display text-sm font-bold text-ink">{item.title}</p>
            <p className="mt-0.5 text-[11px] text-muted">
              {item.subtitle || "查看示范与要领"}
            </p>
          </div>
          <span className="shrink-0 text-[11px] font-extrabold text-accent-text">详情</span>
        </button>
      </div>
    );
  }

  return (
    <button
      type="button"
      disabled={!exerciseId}
      onClick={() => {
        if (!exerciseId) return;
        onOpen(exerciseId);
      }}
      className="pressable flex w-full items-center gap-3 rounded-xl border border-line bg-elevated px-3 py-2.5 text-left disabled:opacity-50"
    >
      <div className="h-14 w-14 shrink-0 overflow-hidden rounded-lg border border-line bg-bg">
        {staticThumb ? (
          <img src={resolveMediaUrl(staticThumb)} alt="" className="h-full w-full object-contain" />
        ) : (
          <div className="grid h-full place-items-center text-[10px] font-bold text-muted">
            无图
          </div>
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate font-display text-sm font-bold text-ink">{item.title}</p>
        <p className="mt-0.5 text-[11px] text-muted">
          {item.subtitle || "查看示范与要领"}
        </p>
      </div>
      <span className="shrink-0 text-[11px] font-extrabold text-accent-text">详情</span>
    </button>
  );
}

export function ExerciseRefCards({ card }: Props) {
  const navigate = useNavigate();
  const items = card.items || [];
  if (!items.length) return null;

  return (
    <div className="mt-2.5 space-y-2">
      <p className="px-0.5 text-[11px] font-bold text-muted">相关动作</p>
      {items.map((item) => (
        <RefCardItem
          key={item.id}
          item={item}
          onOpen={(exerciseId) => {
            navigate(`/exercises/${encodeURIComponent(exerciseId)}`, {
              state: { from: "coach" },
            });
          }}
        />
      ))}
    </div>
  );
}
