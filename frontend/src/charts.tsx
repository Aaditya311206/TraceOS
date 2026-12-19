import { lazy, Suspense } from 'react'
import type { ComposeOption } from 'echarts/core'
import type { LineSeriesOption, GraphSeriesOption, CustomSeriesOption } from 'echarts/charts'
import type { GridComponentOption, TooltipComponentOption, DataZoomComponentOption } from 'echarts/components'

export type ChartOption = ComposeOption<LineSeriesOption | CustomSeriesOption | GraphSeriesOption | GridComponentOption | TooltipComponentOption | DataZoomComponentOption>
const Canvas = lazy(() => import('./chart-canvas'))

export function Chart(props: Parameters<typeof Canvas>[0]) {
  return <Suspense fallback={<div className="empty" style={{height: props.height ?? 238}}>Loading visualization…</div>}><Canvas {...props}/></Suspense>
}

export function palette() {
  const css = getComputedStyle(document.documentElement)
  return { text: css.getPropertyValue('--muted').trim(), line: css.getPropertyValue('--border').trim(),
    accent: css.getPropertyValue('--accent').trim(), surface: css.getPropertyValue('--panel').trim(),
    bright: css.getPropertyValue('--text').trim(), blue: css.getPropertyValue('--blue').trim(), amber: css.getPropertyValue('--amber').trim(), purple: css.getPropertyValue('--purple').trim() }
}

export function lineOptions(lines: { name: string; data: [number, number | null][]; color?: string }[], unit: string, zoom = false): ChartOption {
  const c = palette()
  return { animation: false, grid: { left: 54, right: 22, top: 21, bottom: zoom ? 58 : 33 },
    xAxis: { type: 'value', min: 'dataMin', max: 'dataMax', axisLabel: { color: c.text, formatter: '{value}s', hideOverlap: true }, axisLine: { lineStyle: { color: c.line } }, splitLine: { show: false } },
    yAxis: { type: 'value', min: 0, axisLabel: { color: c.text, formatter: `{value}${unit}` }, splitLine: { lineStyle: { color: c.line, type: 'dashed' } } },
    tooltip: { trigger: 'axis', className: 'chart-tooltip', valueFormatter: value => value == null ? 'Unavailable' : `${Number(value).toFixed(2)} ${unit}` },
    ...(zoom && { dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 12, textStyle: { color: c.text }, borderColor: c.line, fillerColor: '#4ecab32b' }] }),
    series: lines.map((line, index) => ({ name: line.name, type: 'line', data: line.data, showSymbol: line.data.length < 3,
      symbolSize: 5, connectNulls: false, sampling: 'lttb', lineStyle: { width: 1.8 }, color: line.color ?? (index ? c.blue : c.accent),
      ...(lines.length === 1 && { areaStyle: { opacity: .045 } }) })) }
}
