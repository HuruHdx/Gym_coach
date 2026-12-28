/**
 * /coach 多模态拍照前端预压与上传：
 * - 严格拦截 video/*（引导去「动作分析」）
 * - 原图硬限 20MB
 * - createImageBitmap(..., { imageOrientation: "from-image" }) 纠偏竖拍旋转
 * - <canvas> 缩至最长边 <= 1280px，输出 JPEG q=0.82（天然剥离全部 EXIF 隐私元数据）
 */

import { api } from "./api";

export const VISION_MAX_IMAGES = 3;
export const VISION_MAX_RAW_BYTES = 20 * 1024 * 1024;
export const VISION_MAX_EDGE_PX = 1280;
export const VISION_MIN_EDGE_PX = 120;
export const VISION_JPEG_QUALITY = 0.82;

export type UploadedChatImage = {
  image_key: string;
  url: string;
  sha256: string;
};

export function isVideoFile(file: File): boolean {
  if ((file.type || "").toLowerCase().startsWith("video/")) return true;
  return /\.(mp4|mov|m4v|avi|mkv|webm|3gp)$/i.test(file.name || "");
}

async function decodeToCanvasSource(
  file: File,
): Promise<{ width: number; height: number; draw: (ctx: CanvasRenderingContext2D, w: number, h: number) => void; cleanup: () => void }> {
  if (typeof createImageBitmap === "function") {
    try {
      const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
      return {
        width: bmp.width,
        height: bmp.height,
        draw: (ctx, w, h) => ctx.drawImage(bmp, 0, 0, w, h),
        cleanup: () => bmp.close(),
      };
    } catch {
      // 回落 Image 元素解码
    }
  }
  const objectUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("无法读取该图片，请换一张 JPG/PNG 照片"));
      el.src = objectUrl;
    });
    return {
      width: img.naturalWidth || img.width,
      height: img.naturalHeight || img.height,
      draw: (ctx, w, h) => ctx.drawImage(img, 0, 0, w, h),
      cleanup: () => URL.revokeObjectURL(objectUrl),
    };
  } catch (e) {
    URL.revokeObjectURL(objectUrl);
    throw e;
  }
}

export async function compressChatImage(file: File): Promise<File> {
  if (isVideoFile(file)) {
    throw new Error("对话区仅支持发照片，分析动作视频请前往「训练 → 动作分析」");
  }
  if (file.size > VISION_MAX_RAW_BYTES) {
    throw new Error("单张原图不能超过 20MB");
  }
  const src = await decodeToCanvasSource(file);
  try {
    const { width, height } = src;
    if (Math.min(width, height) < VISION_MIN_EDGE_PX) {
      throw new Error(`图片分辨率太小（需至少 ${VISION_MIN_EDGE_PX}px），请拍清楚主体后再发`);
    }
    const maxDim = Math.max(width, height);
    const scale = maxDim > VISION_MAX_EDGE_PX ? VISION_MAX_EDGE_PX / maxDim : 1;
    const targetW = Math.max(1, Math.round(width * scale));
    const targetH = Math.max(1, Math.round(height * scale));

    const canvas = document.createElement("canvas");
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("当前浏览器不支持图片压缩，请重试");
    }
    // 铺白底防透明 PNG 转 JPEG 变黑
    ctx.fillStyle = "#FFFFFF";
    ctx.fillRect(0, 0, targetW, targetH);
    src.draw(ctx, targetW, targetH);

    const blob = await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (b) => (b ? resolve(b) : reject(new Error("图片编码失败，请换一张重试"))),
        "image/jpeg",
        VISION_JPEG_QUALITY,
      );
    });
    const baseName = (file.name || "photo").replace(/\.[^.]+$/, "");
    return new File([blob], `${baseName}.jpg`, { type: "image/jpeg" });
  } finally {
    src.cleanup();
  }
}

export async function uploadCompressedChatImages(files: File[]): Promise<UploadedChatImage[]> {
  if (!files.length) return [];
  if (files.length > VISION_MAX_IMAGES) {
    throw new Error(`单次最多选择 ${VISION_MAX_IMAGES} 张照片`);
  }
  const compressed = await Promise.all(files.map((f) => compressChatImage(f)));
  const fd = new FormData();
  for (const f of compressed) {
    fd.append("files", f, f.name);
  }
  const res = await api<{ items: UploadedChatImage[] }>("/api/chat/images", {
    method: "POST",
    body: fd,
    timeoutMs: 30_000,
    timeoutMessage: "照片上传超时，请检查网络后重试",
  });
  return res.items || [];
}
