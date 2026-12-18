import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, GridComponent, TooltipComponent, CanvasRenderer]);

export type DailyBarPoint = {
  date: string;
  label: string;
  volumeKg: number;
  sets: number;
  muscles: string[];
  trained: boolean;
  isToday: boolean;
};

function cssVar(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** 周/月每日训练柱状图（ECharts 按需引入，自适应当前主题变量） */
export function PeriodBarChart({
  days,
  metric,
  period,
}: {
  days: DailyBarPoint[];
  metric: "volume" | "sets";
  period: "week" | "month";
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
    if (!inst || days.length === 0) return;

    const ink = cssVar("--text-1", "#17161c");
    const muted = cssVar("--text-2", "#6b6880");
    const line = cssVar("--line", "#e5e3ef");
    const accent = cssVar("--accent", "#7c5cff");
    const accentText = cssVar("--accent-text", "#5b3fd9");
    const surface = cssVar("--surface", "#ffffff");

    const xLabels = days.map((d) =>
      period === "month" ? d.date.slice(8).replace(/^0/, "") : d.label,
    );

    const seriesData = days.map((d) => {
      const val = metric === "volume" ? Math.round(d.volumeKg) : d.sets;
      return {
        value: val,
        itemStyle: {
          borderRadius: [6, 6, 2, 2],
          color:
            val > 0
              ? new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: accent },
                  { offset: 1, color: accentText },
                ])
              : line,
          opacity: val > 0 ? 1 : 0.45,
        },
      };
    });

    inst.setOption({
      animationDuration: 420,
      grid: { left: 4, right: 4, top: 18, bottom: 2, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "none" },
        backgroundColor: ink,
        borderWidth: 0,
        padding: [8, 10],
        textStyle: { color: surface, fontSize: 12 },
        formatter: (raw: unknown) => {
          const item = Array.isArray(raw) ? raw[0] : raw;
          const idx = (item as { dataIndex?: number }).dataIndex ?? 0;
          const d = days[idx];
          if (!d) return "";
          const muscles = d.muscles.length ? ` · ${d.muscles.join(" / ")}` : "";
          const valText =
            metric === "volume"
              ? `容量 ${Math.round(d.volumeKg).toLocaleString("zh-CN")} kg`
              : `完成 ${d.sets} 组`;
          return `${d.date.slice(5)}${muscles}<br/><b>${d.trained || d.sets > 0 ? valText : "休息日"}</b>`;
        },
      },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLine: { lineStyle: { color: line } },
        axisTick: { show: false },
        axisLabel: {
          color: muted,
          fontSize: 10.5,
          interval: period === "month" ? 4 : 0,
        },
      },
      yAxis: {
        type: "value",
        min: 0,
        minInterval: 1,
        splitNumber: 3,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: line, type: "dashed" } },
        axisLabel: {
          color: muted,
          fontSize: 10,
          formatter: (v: number) =>
            metric === "volume" && v >= 1000 ? `${(v / 1000).toFixed(0)}k` : `${v}`,
        },
      },
      series: [
        {
          type: "bar",
          data: seriesData,
          barMaxWidth: period === "week" ? 22 : 8,
        },
      ],
    });
  }, [days, metric, period]);

  return <div ref={host} className="h-40 w-full" />;
}
