import {
  CIRCUMFERENCE_GROUPS,
  type CircumferenceGroup,
  type CircumferenceKey,
} from "../lib/bodyMetricsStore";

type Props = {
  gender?: string | null;
  latest: Partial<Record<CircumferenceKey, number>>;
  onSelectGroup: (group: CircumferenceGroup) => void;
};

/**
 * 一体化极简人体剪影（无肌肉分缝，专用于身体围度标注）。
 * 中心剪影 viewBox: 0 0 220 380；左右两侧悬浮可点击的围度标签，用 SVG 直角引线相连。
 */
export function BodySilhouette({ gender, latest, onSelectGroup }: Props) {
  const isFemale = gender === "female" || gender === "女";

  const leftGroups = CIRCUMFERENCE_GROUPS.filter((g) => g.side === "left");
  const rightGroups = CIRCUMFERENCE_GROUPS.filter((g) => g.side === "right");

  return (
    <div className="relative mx-auto w-full max-w-[360px] select-none py-2">
      {/* 底层 SVG：完整人体剪影 + 引线 + 锚点圆点 */}
      <svg
        viewBox="0 0 360 380"
        className="block h-auto w-full"
        aria-label="身体围度示意图"
      >
        <defs>
          <linearGradient id="body-sil-grad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--line-strong)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--line-strong)" stopOpacity="0.24" />
          </linearGradient>
        </defs>

        {/* 人体剪影居中偏移 x +70，使 220 宽的身体落在 70~290 区间 */}
        <g transform="translate(70, 0)">
          {/* 头部 */}
          <ellipse
            cx="110"
            cy="32"
            rx={isFemale ? 16.5 : 17.5}
            ry="20.5"
            fill="url(#body-sil-grad)"
          />
          {/* 一体化躯干与四肢剪影 */}
          <path
            d={isFemale ? FEMALE_SILHOUETTE_PATH : MALE_SILHOUETTE_PATH}
            fill="url(#body-sil-grad)"
          />
        </g>

        {/* 左侧引线与圆点 */}
        {leftGroups.map((g) => {
          const ax = g.anchor.x + 70;
          const ay = g.anchor.y;
          const ly = (g.topPct / 100) * 380 + 10;
          const hasVal = g.keys.some((k) => latest[k] != null);
          return (
            <g key={g.id}>
              <polyline
                points={`78,${ly} ${ax - 12},${ly} ${ax},${ay}`}
                fill="none"
                stroke={hasVal ? "var(--accent-text)" : "var(--line-strong)"}
                strokeOpacity={hasVal ? 0.55 : 0.7}
                strokeWidth="1.2"
              />
              <circle
                cx={ax}
                cy={ay}
                r="4"
                fill={hasVal ? "var(--accent)" : "var(--surface)"}
                stroke={hasVal ? "var(--accent-text)" : "var(--line-strong)"}
                strokeWidth="1.5"
              />
            </g>
          );
        })}

        {/* 右侧引线与圆点 */}
        {rightGroups.map((g) => {
          const ax = g.anchor.x + 70;
          const ay = g.anchor.y;
          const ly = (g.topPct / 100) * 380 + 10;
          const hasVal = g.keys.some((k) => latest[k] != null);
          return (
            <g key={g.id}>
              <polyline
                points={`282,${ly} ${ax + 12},${ly} ${ax},${ay}`}
                fill="none"
                stroke={hasVal ? "var(--accent-text)" : "var(--line-strong)"}
                strokeOpacity={hasVal ? 0.55 : 0.7}
                strokeWidth="1.2"
              />
              <circle
                cx={ax}
                cy={ay}
                r="4"
                fill={hasVal ? "var(--accent)" : "var(--surface)"}
                stroke={hasVal ? "var(--accent-text)" : "var(--line-strong)"}
                strokeWidth="1.5"
              />
            </g>
          );
        })}
      </svg>

      {/* 左侧可点击标签层 */}
      {leftGroups.map((g) => (
        <GroupLabelButton
          key={g.id}
          group={g}
          latest={latest}
          align="left"
          onClick={() => onSelectGroup(g)}
        />
      ))}

      {/* 右侧可点击标签层 */}
      {rightGroups.map((g) => (
        <GroupLabelButton
          key={g.id}
          group={g}
          latest={latest}
          align="right"
          onClick={() => onSelectGroup(g)}
        />
      ))}
    </div>
  );
}

function GroupLabelButton({
  group,
  latest,
  align,
  onClick,
}: {
  group: CircumferenceGroup;
  latest: Partial<Record<CircumferenceKey, number>>;
  align: "left" | "right";
  onClick: () => void;
}) {
  const isPair = group.keys.length === 2;
  const v0 = latest[group.keys[0]];
  const v1 = isPair ? latest[group.keys[1]] : undefined;
  const hasAny = v0 != null || v1 != null;

  return (
    <button
      type="button"
      onClick={onClick}
      style={{ top: `${group.topPct}%` }}
      className={[
        "pressable absolute flex flex-col rounded-lg px-1.5 py-1 transition-colors",
        align === "left" ? "left-0 items-start text-left" : "right-0 items-end text-right",
      ].join(" ")}
    >
      <span
        className={`text-[12px] font-bold leading-tight ${
          hasAny ? "text-accent-text" : "text-ink"
        }`}
      >
        {group.label}
      </span>
      {isPair ? (
        <span className="num mt-0.5 text-[11px] leading-tight text-muted">
          左 {v0 != null ? `${v0}` : "—"} · 右 {v1 != null ? `${v1}` : "—"}
        </span>
      ) : (
        <span className="num mt-0.5 text-[11px] leading-tight text-muted">
          {v0 != null ? `${v0} cm` : "点此记录"}
        </span>
      )}
    </button>
  );
}

/** 光滑一体化男性剪影（无分块，220×380 坐标系） */
const MALE_SILHOUETTE_PATH = [
  "M 101 51",
  "C 101 57, 98 63, 93 66",
  "L 72 72",
  "C 61 75, 56 83, 55 96",
  "L 49 144",
  "C 47 160, 44 176, 43 189",
  "C 42 197, 49 199, 53 191",
  "C 56 181, 60 163, 64 146",
  "L 72 106",
  "C 74 118, 76 134, 77 148",
  "C 77 160, 74 174, 73 188",
  "C 72 206, 74 234, 78 262",
  "L 82 308",
  "C 83 328, 84 348, 84 360",
  "C 84 366, 94 367, 96 360",
  "L 100 310",
  "L 105 245",
  "C 107 224, 108 216, 110 216",
  "C 112 216, 113 224, 115 245",
  "L 120 310",
  "L 124 360",
  "C 126 367, 136 366, 136 360",
  "C 136 348, 137 328, 138 308",
  "L 142 262",
  "C 146 234, 148 206, 147 188",
  "C 146 174, 143 160, 143 148",
  "C 144 134, 146 118, 148 106",
  "L 156 146",
  "C 160 163, 164 181, 167 191",
  "C 171 199, 178 197, 177 189",
  "C 176 176, 173 160, 171 144",
  "L 165 96",
  "C 164 83, 159 75, 148 72",
  "L 127 66",
  "C 122 63, 119 57, 119 51",
  "Z",
].join(" ");

/** 光滑一体化女性剪影（腰臀曲线更柔和，220×380 坐标系） */
const FEMALE_SILHOUETTE_PATH = [
  "M 102 51",
  "C 102 57, 99 64, 94 67",
  "L 77 73",
  "C 67 76, 62 84, 60 96",
  "L 54 143",
  "C 52 159, 49 175, 48 188",
  "C 47 196, 54 198, 57 190",
  "C 61 179, 64 162, 68 145",
  "L 75 106",
  "C 77 119, 80 135, 81 149",
  "C 81 161, 74 176, 72 191",
  "C 70 209, 75 236, 80 264",
  "L 84 310",
  "C 85 329, 86 348, 86 360",
  "C 86 366, 95 367, 97 360",
  "L 101 310",
  "L 106 244",
  "C 107 224, 108 216, 110 216",
  "C 112 216, 113 224, 114 244",
  "L 119 310",
  "L 123 360",
  "C 125 367, 134 366, 134 360",
  "C 134 348, 135 329, 136 310",
  "L 140 264",
  "C 145 236, 150 209, 148 191",
  "C 146 176, 139 161, 139 149",
  "C 140 135, 143 119, 145 106",
  "L 152 145",
  "C 156 162, 159 179, 163 190",
  "C 166 198, 173 196, 172 188",
  "C 171 175, 168 159, 166 143",
  "L 160 96",
  "C 158 84, 153 76, 143 73",
  "L 126 67",
  "C 121 64, 118 57, 118 51",
  "Z",
].join(" ");
