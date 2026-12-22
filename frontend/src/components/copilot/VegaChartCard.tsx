"use client";

import { useEffect, useRef, useState } from "react";
import type { Result, VisualizationSpec } from "vega-embed";
import { useTheme } from "@/components/theme-provider";

interface VegaChartCardProps {
  spec: Record<string, unknown>;
}

export function VegaChartCard({ spec }: VegaChartCardProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const { theme } = useTheme();
  const [renderError, setRenderError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let embedResult: Result | null = null;

    async function mountChart() {
      if (!containerRef.current) return;
      try {
        setRenderError(false);
        const { default: embed } = await import("vega-embed");
        if (cancelled || !containerRef.current) return;
        const styles = getComputedStyle(containerRef.current);
        const token = (name: string) => styles.getPropertyValue(name).trim();

        const viewContainer = document.createElement("div");
        viewContainer.style.width = "100%";
        containerRef.current.replaceChildren(viewContainer);
        embedResult = await embed(viewContainer, spec as unknown as VisualizationSpec, {
          mode: "vega-lite",
          renderer: "svg",
          tooltip: { theme: theme === "dark" ? "dark" : "light" },
          actions: {
            export: { svg: true, png: true },
            source: false,
            compiled: false,
            editor: false,
          },
          config: {
            background: "transparent",
            view: { stroke: "transparent" },
            mark: { color: token("--series-1") },
            range: { category: [1, 2, 3, 4, 5, 6].map((index) => token(`--series-${index}`)) },
            axis: {
              labelFont: "IBM Plex Sans, sans-serif",
              titleFont: "IBM Plex Sans, sans-serif",
              gridColor: token("--border-subtle"),
              gridOpacity: .62,
              gridDash: [3, 5],
              domain: false,
              tickSize: 3,
              tickColor: token("--border-strong"),
              labelColor: token("--text-secondary"),
              titleColor: token("--text-primary"),
            },
            axisX: { grid: false },
            legend: { labelColor: token("--text-secondary"), titleColor: token("--text-primary") },
            title: {
              font: "IBM Plex Sans, sans-serif",
              fontSize: 13,
              anchor: "start",
              color: token("--text-primary"),
            },
          },
        });
        if (cancelled) embedResult.finalize();
        else viewContainer.classList.add("chart-content-ready");
      } catch {
        if (!cancelled) {
          setRenderError(true);
        }
      }
    }

    void mountChart();

    return () => {
      cancelled = true;
      embedResult?.finalize();
    };
  }, [spec, theme]);

  return (
    <div className="motion-chart w-full overflow-x-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 sm:p-4">
      {renderError && <p role="status" className="text-xs text-[var(--text-secondary)]">Chart unavailable. The result data is available in the table view.</p>}
      <div ref={containerRef} hidden={renderError} className="w-full min-h-[240px]" />
    </div>
  );
}
