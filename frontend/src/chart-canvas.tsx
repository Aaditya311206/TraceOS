import { useEffect, useRef } from 'react'
import { init, use } from 'echarts/core'
import { LineChart, CustomChart, GraphChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, DataZoomComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { ChartOption } from './charts'

use([LineChart, CustomChart, GraphChart, GridComponent, TooltipComponent, DataZoomComponent, CanvasRenderer])

export default function ChartCanvas({ option, label, height = 238, onClick }: { option: ChartOption; label: string; height?: number; onClick?: (index: number, name: string) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<ReturnType<typeof init> | null>(null)
  const handler = useRef(onClick)
  handler.current = onClick
  useEffect(() => {
    const current = init(ref.current!, undefined, { renderer: 'canvas' })
    chart.current = current
    const observer = new ResizeObserver(() => current.resize())
    observer.observe(ref.current!)
    current.on('click', event => handler.current?.(event.dataIndex, event.name))
    return () => { observer.disconnect(); current.dispose(); chart.current = null }
  }, [])
  useEffect(() => { chart.current?.setOption(option, { notMerge: true }) }, [option])
  return <div ref={ref} role="img" aria-label={label} style={{ height, minWidth: 0 }} />
}
