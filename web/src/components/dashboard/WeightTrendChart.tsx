import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

export type TrendPoint = {
  date: string;
  weight: number;
  reps: number | null;
  volume?: number | null;
  oneRm?: number | null;
};

function cssVar(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** 重量、估算 1RM、单场容量或次数走势。 */
export function WeightTrendChart({
  points,
  metric = "weight",
  unit = "kg",
}: {
  points: TrendPoint[];
  metric?: "weight" | "1rm" | "volume" | "reps";
  unit?: "kg" | "jin";
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const inst = echarts.init(el);
    chart.current = inst;
    const ro = new ResizeObserver(() => inst.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      inst.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const inst = chart.current;
    if (!inst || points.length === 0) return;

    const ink = cssVar("--text-1", cssVar("--ink", "currentColor"));
    const muted = cssVar("--text-2", cssVar("--ink-muted", "currentColor"));
    const line = cssVar("--line", "currentColor");
    const accent = cssVar("--accent", "currentColor");
    const accentText = cssVar("--accent-text", ink);
    const bg = cssVar("--surface", cssVar("--bg-elevated", "transparent"));

    const mul = unit === "jin" ? 2 : 1;
    const unitLabel = unit === "jin" ? "斤" : "kg";
    const labels = points.map((p) => (p.date.length > 5 ? p.date.slice(5) : p.date));
    const values = points.map((p) => {
      if (metric === "reps") return p.reps ?? 0;
      const raw =
        metric === "volume"
          ? p.volume ?? 0
          : metric === "1rm"
            ? p.oneRm ?? p.weight
            : p.weight;
      return Math.round(raw * mul * 10) / 10;
    });

    const maxVal = values.length >= 2 ? Math.max(...values) : null;
    const minVal = values.length >= 2 ? Math.min(...values) : null;
    const peakIdx =
      maxVal != null && minVal != null && maxVal > minVal
        ? values.lastIndexOf(maxVal)
        : -1;

    const seriesPoints = values.map((val, idx) =>
      idx === peakIdx
        ? {
            value: val,
            symbolSize: 10,
            itemStyle: {
              color: accentText,
              borderColor: bg,
              borderWidth: 2,
            },
          }
        : val,
    );

    inst.setOption({
      animationDuration: 420,
      grid: { left: 8, right: 12, top: 28, bottom: 8, containLabel: true },
      tooltip: {
        trigger: "axis",
        backgroundColor: ink,
        borderWidth: 0,
        padding: [8, 10],
        textStyle: { color: bg, fontSize: 12 },
        formatter: (raw: unknown) => {
          const item = Array.isArray(raw) ? raw[0] : raw;
          const idx = (item as { dataIndex?: number }).dataIndex ?? 0;
          const p = points[idx];
          const val = values[idx];
          if (!p) return "";
          const peakTag = idx === peakIdx ? " · 峰值" : "";
          if (metric === "reps") {
            return `${p.date}${peakTag}<br/><b>最多 ${val} 次</b>`;
          }
          if (metric === "volume") {
            return `${p.date}${peakTag}<br/><b>容量 ${val.toLocaleString("zh-CN")} ${unitLabel}</b>`;
          }
          if (metric === "1rm") {
            return `${p.date}${peakTag}<br/><b>估算 1RM ${val} ${unitLabel}</b>`;
          }
          const reps = p.reps != null ? ` × ${p.reps}` : "";
          return `${p.date}${peakTag}<br/><b>${val} ${unitLabel}${reps}</b>`;
        },
      },
      xAxis: {
        type: "category",
        data: labels,
        boundaryGap: false,
        axisLine: { lineStyle: { color: line } },
        axisTick: { show: false },
        axisLabel: { color: muted, fontSize: 11, margin: 12 },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitNumber: 3,
        axisLabel: {
          color: muted,
          fontSize: 11,
          formatter: (v: number) => (Number.isInteger(v) ? String(v) : v.toFixed(1)),
        },
        splitLine: { lineStyle: { color: line, type: "dashed" } },
      },
      series: [
        {
          type: "line",
          data: seriesPoints,
          smooth: 0.25,
          symbol: "circle",
          symbolSize: 7,
          showSymbol: true,
          lineStyle: { width: 2.5, color: accentText },
          itemStyle: {
            color: accent,
            borderColor: accentText,
            borderWidth: 2,
          },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: hexAlpha(accent, 0.35) },
              { offset: 1, color: hexAlpha(accent, 0.02) },
            ]),
          },
          label: {
            show: points.length <= 6,
            position: "top",
            color: ink,
            fontSize: 11,
            fontWeight: 700,
            formatter: (p: { value?: number }) => `${p.value ?? ""}`,
          },
        },
      ],
    });
  }, [points, metric, unit]);

  return <div ref={host} className={points.length === 0 ? "hidden" : "h-[220px] w-full"} />;
}

function hexAlpha(color: string, alpha: number) {
  const hex = color.replace("#", "").trim();
  if (hex.length !== 6) return `rgba(124,92,246,${alpha})`;
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  if ([r, g, b].some((n) => Number.isNaN(n))) return `rgba(124,92,246,${alpha})`;
  return `rgba(${r},${g},${b},${alpha})`;
}
