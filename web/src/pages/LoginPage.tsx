import { useEffect, useRef, useState, type CSSProperties, type FormEvent } from "react";
import { apiUrl, markAuthed, setToken } from "../lib/api";

type Props = { onDone: () => void };
type Mode = "login" | "register";

type RevealStyle = CSSProperties & {
  "--lb-delay"?: string;
  "--lb-dur"?: string;
};

/**
 * 登录页（暗黑电影风视频页）。
 *
 * 静音循环视频（人物深呼吸蓄力）+ 古典铭刻衬线文案从左向右羽化渐显 + 极简单层熏黑表单轻缓上浮。
 * 认证：手机号 + 密码；POST /api/auth/login 或 /register。
 */
export function LoginPage({ onDone }: Props) {
  const [mode, setMode] = useState<Mode>("login");
  const [phone, setPhone] = useState("");
  const [pass, setPass] = useState("");
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [hint, setHint] = useState("");
  /** 每次失败递增，用来重放抖动动画。 */
  const [attempt, setAttempt] = useState(0);
  const phoneRef = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (err) phoneRef.current?.focus();
  }, [err]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.muted = true;
    void el.play().catch(() => {
      /* 省电模式等拦截自动播放时静默停在首帧 poster */
    });
  }, []);

  async function postAuth(path: "/api/auth/login" | "/api/auth/register") {
    const res = await fetch(apiUrl(path), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: phone.trim(), password: pass }),
    });
    const text = await res.text();
    let detail = "";
    try {
      const body = JSON.parse(text) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* ignore */
    }
    if (!res.ok) {
      throw new Error(detail || `${res.status}: ${text}`);
    }
    if (!text) return {};
    return JSON.parse(text) as Record<string, unknown>;
  }

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    if (busy) return;
    const p = phone.trim();
    if (!/^1[3-9]\d{9}$/.test(p)) {
      setErr("请输入 11 位手机号");
      setHint("");
      setAttempt((n) => n + 1);
      return;
    }
    if (pass.length < 6) {
      setErr("密码至少 6 位");
      setHint("");
      setAttempt((n) => n + 1);
      return;
    }
    setBusy(true);
    setErr("");
    setHint("");
    try {
      if (mode === "register") {
        await postAuth("/api/auth/register");
        // 注册成功不自动进 App：切回登录，让用户主动登一次
        setMode("login");
        setPass("");
        setHint("注册成功，请用手机号登录");
        return;
      }
      const data = await postAuth("/api/auth/login");
      const token = data.access_token;
      if (typeof token !== "string" || !token) {
        throw new Error("登录失败");
      }
      setToken(token);
      markAuthed();
      onDone();
    } catch (error) {
      setErr(error instanceof Error ? error.message : mode === "login" ? "登录失败" : "注册失败");
      setAttempt((n) => n + 1);
    } finally {
      setBusy(false);
    }
  }

  function switchMode(next: Mode) {
    setMode(next);
    setErr("");
    setHint("");
  }

  return (
    <div className="login-brand mx-auto flex h-dvh max-w-md flex-col pt-[env(safe-area-inset-top)]">
      {/* 全屏静音循环呼吸人物背景视频（带首帧 poster 秒开兜底） */}
      <div className="lb-video-layer" aria-hidden>
        <div className="lb-video-frame">
          <video
            ref={videoRef}
            className="lb-video"
            src="/login/warrior-bg.mp4"
            poster="/login/warrior-poster.jpg"
            autoPlay
            loop
            muted
            playsInline
            preload="auto"
          />
          <div className={`lb-scrim ${err ? "is-error" : ""}`} />
        </div>
      </div>

      <div className="lb-wrap flex-1">
        {/* 顶栏极简标识（不遮挡人物头肩） */}
        <header className="flex shrink-0 items-center justify-between pt-6">
          <span className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.22em] text-[var(--lb-ink-2)]">
            <i
              className={`h-[5px] w-[5px] rounded-full ${
                err ? "bg-[var(--lb-danger)]" : "bg-[var(--lb-accent)]"
              }`}
              style={{
                boxShadow: err
                  ? "0 0 9px rgba(248,113,113,.9)"
                  : "0 0 9px rgba(244,244,245,.85)",
              }}
              aria-hidden
            />
            Gym Coach
          </span>
          <span className="text-[9.5px] uppercase tracking-[0.16em] text-[var(--lb-ink-3)]">
            {err ? "Access Denied" : "Train · Log"}
          </span>
        </header>

        {/* 古典铭刻衬线台词（从左向右逐行羽化渐显）+ 底部极简登录表单 */}
        <div className="mt-auto pb-[max(34px,env(safe-area-inset-bottom))] pt-56">
          <div className="mb-7">
            <h1 className="lb-serif-en text-[23px] leading-[1.28] tracking-[0.09em] text-[#FAFAFA] drop-shadow-[0_4px_18px_rgba(0,0,0,0.92)]">
              <span
                className="lb-reveal"
                style={{ "--lb-delay": "140ms", "--lb-dur": "860ms" } as RevealStyle}
              >
                IF YOU WANT IT,
              </span>
              <span
                className="lb-reveal mt-0.5"
                style={{ "--lb-delay": "420ms", "--lb-dur": "920ms" } as RevealStyle}
              >
                YOU GOTTA GET IT.
              </span>
            </h1>
            <p
              className="lb-serif-zh lb-reveal mt-3 text-[13.5px] tracking-[0.26em] text-[rgba(244,244,245,0.82)] drop-shadow-[0_2px_12px_rgba(0,0,0,0.92)]"
              style={{ "--lb-delay": "760ms", "--lb-dur": "880ms" } as RevealStyle}
            >
              渴望，那就全力以赴
            </p>
          </div>

          <form onSubmit={submit} className="lb-form-in">
            <div className="mb-3.5 flex items-center gap-6 text-[12px] tracking-[0.16em]">
              <button
                type="button"
                onClick={() => switchMode("login")}
                className={
                  mode === "login"
                    ? "border-b border-[#FAFAFA] pb-1.5 font-semibold text-[#FAFAFA]"
                    : "pb-1.5 text-[var(--lb-ink-3)]"
                }
              >
                登录
              </button>
              <button
                type="button"
                onClick={() => switchMode("register")}
                className={
                  mode === "register"
                    ? "border-b border-[#FAFAFA] pb-1.5 font-semibold text-[#FAFAFA]"
                    : "pb-1.5 text-[var(--lb-ink-3)]"
                }
              >
                注册
              </button>
            </div>

            <div key={attempt} className={attempt > 0 && err ? "lb-shake" : ""}>
              <div className={`lb-field ${err ? "is-error" : ""}`}>
                <PhoneIcon />
                <input
                  ref={phoneRef}
                  type="tel"
                  inputMode="numeric"
                  autoComplete="tel"
                  placeholder="手机号"
                  value={phone}
                  maxLength={11}
                  onChange={(event) => {
                    setPhone(event.target.value.replace(/\D/g, "").slice(0, 11));
                    if (err) setErr("");
                  }}
                  aria-label="手机号"
                />
              </div>

              <div className={`lb-field mt-2.5 ${err ? "is-error" : ""}`}>
                <LockIcon />
                <input
                  type={visible ? "text" : "password"}
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  placeholder={mode === "register" ? "设置密码（至少 6 位）" : "密码"}
                  value={pass}
                  onChange={(event) => {
                    setPass(event.target.value);
                    if (err) setErr("");
                  }}
                  aria-label="密码"
                />
                <button
                  type="button"
                  aria-label={visible ? "隐藏密码" : "显示密码"}
                  onClick={() => setVisible((v) => !v)}
                  className="grid shrink-0 place-items-center p-1 text-[var(--lb-ink-3)]"
                >
                  {visible ? <EyeOff /> : <Eye />}
                </button>
              </div>

              <button
                type="submit"
                disabled={busy}
                className="pressable mt-3.5 flex h-[48px] w-full items-center justify-center gap-2 rounded-[12px] text-[14.5px] font-semibold tracking-[0.06em] transition-opacity duration-state disabled:opacity-60"
                style={{
                  background: err
                    ? "var(--lb-danger)"
                    : "linear-gradient(180deg, #FFFFFF 0%, #E4E4E7 100%)",
                  color: err ? "#1a0d0d" : "#09090B",
                  boxShadow: err
                    ? "0 8px 22px rgba(248,113,113,0.22)"
                    : "inset 0 1px 0 rgba(255,255,255,0.9), 0 10px 26px rgba(0,0,0,0.55)",
                }}
              >
                {busy
                  ? "请稍候…"
                  : err
                    ? "重试"
                    : mode === "login"
                      ? "进入训练场"
                      : "注册账号"}
                {busy ? <Spinner /> : <Arrow />}
              </button>
            </div>

            {err && (
              <p className="mt-3 text-[11px] leading-relaxed text-[rgba(252,165,165,.92)]">
                {err}
              </p>
            )}
            {!err && hint && (
              <p className="mt-3 text-center text-[11px] leading-relaxed text-[#FAFAFA]">
                {hint}
              </p>
            )}
          </form>
        </div>
      </div>
    </div>
  );
}

function PhoneIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className="shrink-0" aria-hidden>
      <rect x="6" y="2.5" width="12" height="19" rx="2.5" />
      <path d="M10.5 18h3" />
    </svg>
  );
}

function LockIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className="shrink-0" aria-hidden>
      <rect x="4.5" y="10.5" width="15" height="10" rx="2.5" />
      <path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" />
    </svg>
  );
}

function Eye() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function EyeOff() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden>
      <path d="M3 3l18 18" />
      <path d="M10.6 6.2A9.6 9.6 0 0 1 12 6c6 0 9.5 6 9.5 6a15.4 15.4 0 0 1-3.3 3.9" />
      <path d="M6.4 8A15.2 15.2 0 0 0 2.5 12S6 18 12 18a9.6 9.6 0 0 0 3.9-.8" />
    </svg>
  );
}

function Arrow() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M4 12h15M13 6l6 6-6 6" />
    </svg>
  );
}

function Spinner() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden className="animate-spin">
      <path d="M12 3a9 9 0 1 0 9 9" />
    </svg>
  );
}
