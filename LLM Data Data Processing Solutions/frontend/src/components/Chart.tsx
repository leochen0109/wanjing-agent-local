"use client";
import { agentFamily } from "@/lib/api";
import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { BarChart, HeatmapChart, LineChart, PieChart, ScatterChart, SunburstChart, RadarChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent, VisualMapComponent, MarkLineComponent, RadarComponent, DatasetComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";

echarts.use([BarChart, HeatmapChart, LineChart, PieChart, ScatterChart, SunburstChart, RadarChart, GridComponent, LegendComponent,
  TooltipComponent, VisualMapComponent, MarkLineComponent, RadarComponent, DatasetComponent, SVGRenderer]);

export type Theme = Record<string, string>;

const VARS = ["--ink", "--ink-2", "--ink-3", "--panel", "--panel-2", "--line", "--grid", "--axis", "--s1", "--s2", "--s3", "--s4", "--s7",
  "--good", "--bad", "--warn", "--accent", "--seq-0", "--seq-1", "--seq-2", "--seq-3", "--seq-4"];

function readTheme(): Theme {
  const cs = getComputedStyle(document.documentElement);
  const t: Theme = {};
  for (const v of VARS) t[v.slice(2)] = cs.getPropertyValue(v).trim();
  return t;
}

function useTheme(): Theme | null {
  const [t, setT] = useState<Theme | null>(null);
  useEffect(() => {
    setT(readTheme());
    const mo = new MutationObserver(() => setT(readTheme()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => mo.disconnect();
  }, []);
  return t;
}

/** Shared chrome: recessive axes, hairline grid, system ink, tooltips on. */
export function base(t: Theme) {
  const axis = {
    axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false },
    axisLabel: { color: t["ink-2"], fontSize: 11 }, splitLine: { lineStyle: { color: t.grid } },
    nameTextStyle: { color: t["ink-3"], fontSize: 11 },
  };
  return {
    textStyle: { fontFamily: "Inter Variable, system-ui, sans-serif", color: t.ink },
    grid: { left: 8, right: 16, top: 28, bottom: 8, containLabel: true },
    tooltip: { backgroundColor: t.panel, borderColor: t.line, textStyle: { color: t.ink, fontSize: 12 }, extraCssText: "box-shadow:0 4px 16px rgba(0,0,0,.12);border-radius:8px;" },
    legend: { textStyle: { color: t["ink-2"], fontSize: 12 }, icon: "roundRect", itemWidth: 10, itemHeight: 10, top: 0, right: 0 },
    axis,
  };
}

export function Chart({ option, height = 260, onClick }: { option: (t: Theme) => any; height?: number; onClick?: (p: any) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const t = useTheme();
  const clickRef = useRef(onClick);
  clickRef.current = onClick;

  useEffect(() => {
    if (!el.current) return;
    inst.current = echarts.init(el.current, undefined, { renderer: "svg" });
    inst.current.on("click", (p) => clickRef.current?.(p));
    const ro = new ResizeObserver(() => inst.current?.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); inst.current?.dispose(); inst.current = null; };
  }, []);

  useEffect(() => {
    if (!t || !inst.current) return;
    inst.current.setOption(option(t), true);
  });

  return <div ref={el} style={{ height, width: "100%", cursor: onClick ? "pointer" : undefined }} />;
}

export const AGENT_VAR: Record<string, string> = { V1: "s1", V2: "s2", V3: "s3", REAL: "s7" };
export const agentHex = (t: Theme, label: string) => t[AGENT_VAR[agentFamily(label)] || "ink-3"];

/** Label ink for a sequential-ramp cell: the ramp runs light→dark in light mode and dark→light in dark mode. */
export function heatInk(t: Theme, v: number) {
  const dark = document.documentElement.dataset.theme === "dark";
  return v > 0.55 ? (dark ? "#0d0f13" : "#ffffff") : t.ink;
}
