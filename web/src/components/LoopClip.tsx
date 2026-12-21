import { useEffect, useRef, useState } from "react";
import { resolveMediaUrl } from "../lib/api";

type Props = {
  src: string;
  poster?: string | null;
  alt?: string;
  className?: string;
  /** 列表场景：进入视口再播，离开暂停 */
  lazy?: boolean;
  /** 探测到视频真实宽高比（width / height）时回调 */
  onAspectRatio?: (ratio: number) => void;
};

function isLoopVideo(url: string) {
  return /\.(mp4|webm|mov)(\?|$)/i.test(url);
}

/**
 * 动作示范：静音循环小 MP4；存量 jpg/png/gif/webp 自动回退 img。
 */
export function LoopClip({ src, poster, alt = "", className = "", lazy = false, onAspectRatio }: Props) {
  const mediaSrc = resolveMediaUrl(src);
  const mediaPoster = resolveMediaUrl(poster);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [inView, setInView] = useState(!lazy);
  const asVideo = isLoopVideo(src) || isLoopVideo(mediaSrc);

  useEffect(() => {
    if (!lazy || !asVideo) return;
    const el = videoRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        const hit = entries.some((e) => e.isIntersecting);
        setInView(hit);
      },
      { rootMargin: "40px", threshold: 0.15 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [lazy, asVideo, mediaSrc]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el || !asVideo) return;
    if (inView) {
      void el.play().catch(() => {
        /* 自动播放被拒时静默，用户点开详情仍可看 */
      });
    } else {
      el.pause();
    }
  }, [inView, asVideo, mediaSrc]);

  if (!asVideo) {
    return <img src={mediaSrc} alt={alt} className={className} loading="lazy" />;
  }

  return (
    <video
      ref={videoRef}
      src={mediaSrc}
      poster={mediaPoster || undefined}
      className={className}
      muted
      loop
      playsInline
      autoPlay={!lazy}
      preload="metadata"
      aria-label={alt || undefined}
      onLoadedMetadata={(e) => {
        const el = e.currentTarget;
        if (onAspectRatio && el.videoWidth > 0 && el.videoHeight > 0) {
          onAspectRatio(el.videoWidth / el.videoHeight);
        }
      }}
    />
  );
}
