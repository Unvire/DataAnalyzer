import base64
import copy
from typing import Any

import numpy as np
import plotly.graph_objects as go


LIGHT_PAPER_BG = '#ffffff'
LIGHT_PLOT_BG = '#fafbfc'
LIGHT_GRID = '#e5e7eb'
LIGHT_TEXT = '#1f2328'
LIGHT_TITLE = '#111827'
LIGHT_MUTED = '#57606a'

LIGHT_PALETTE_MAP = {
    '#4c8dff': '#2563eb',
    '#26c6da': '#0891b2',
    '#ab47bc': '#9333ea',
    '#ffca28': '#d97706',
    '#ec407a': '#db2777',
    '#66bb6a': '#16a34a',
    '#ff7043': '#ea580c',
    '#ef5350': '#dc2626',
    '#ffa726': '#d97706',
    '#ffd600': '#eab308',
    '#ffe600': '#eab308',
    '#ffffff': '#111827',
    '#fff': '#111827',
    'white': '#111827',
    '#f5f5f5': '#1f2328',
    '#e8eaed': '#1f2328',
    '#dfe1e5': LIGHT_TEXT,
    '#9da0a8': LIGHT_MUTED,
    '#35373c': LIGHT_GRID,
    '#2b2d30': '#f3f4f6',
    '#26282e': LIGHT_PLOT_BG,
    '#1e1f22': LIGHT_PAPER_BG,
}


def _remapColor(color: Any) -> Any:
    if isinstance(color, str):
        return LIGHT_PALETTE_MAP.get(color.strip().lower(), color)
    if isinstance(color, (list, tuple)):
        return [_remapColor(c) for c in color]
    return color


def _isPlotlyBdataDict(obj: Any) -> bool:
    return isinstance(obj, dict) and 'bdata' in obj and 'dtype' in obj


def _decodePlotlyArray(raw: Any) -> Any:
    if not _isPlotlyBdataDict(raw):
        return raw
    buf = base64.b64decode(raw['bdata'])
    arr = np.frombuffer(buf, dtype=np.dtype(raw['dtype']))
    shapeStr = raw.get('shape')
    if isinstance(shapeStr, str) and shapeStr.strip():
        dims = tuple(int(part.strip()) for part in shapeStr.split(',') if part.strip())
        if dims:
            arr = arr.reshape(dims)
    return arr.copy()


def _isSequenceLikeTrace(traceDict: dict[str, Any]) -> bool:
    tType = str(traceDict.get('type', 'scatter')).lower()
    if tType not in ('scatter', 'scattergl'):
        return False
    mode = str(traceDict.get('mode', 'markers')).lower()
    if mode == 'lines':
        return False
    name = str(traceDict.get('name', '')).lower()
    if any(tag in name for tag in ('lsl', 'usl', 'limit', 'boundary', 'sn:', 'highlight', 'gauss', 'normal')):
        return False
    return True


def decimateMinMaxIndices(
    yValues: np.ndarray,
    maxPoints: int,
    preserveMask: np.ndarray | None = None,
) -> np.ndarray:
    """
    Min-Max envelope decimation preserving visual extrema, endpoints,
    and 100% of indices flagged in preserveMask (e.g. out-of-limits fails).
    Returns sorted unique integer indices.
    """
    n = len(yValues)
    if n <= maxPoints or maxPoints < 4:
        return np.arange(n, dtype=np.int64)

    mustKeep = np.zeros(n, dtype=bool)
    mustKeep[0] = True
    mustKeep[-1] = True
    if preserveMask is not None and len(preserveMask) == n:
        mustKeep |= preserveMask

    bucketCount = max(2, maxPoints // 2)
    edges = np.linspace(0, n, bucketCount + 1, dtype=np.int64)

    selected: list[int] = []
    for b in range(bucketCount):
        start = int(edges[b])
        end = int(edges[b + 1])
        if end <= start:
            continue
        seg = yValues[start:end]
        finiteIdx = np.flatnonzero(np.isfinite(seg))
        if finiteIdx.size == 0:
            selected.append(start)
            continue
        finiteSeg = seg[finiteIdx]
        minLocal = int(finiteIdx[int(np.argmin(finiteSeg))]) + start
        maxLocal = int(finiteIdx[int(np.argmax(finiteSeg))]) + start
        if minLocal <= maxLocal:
            selected.append(minLocal)
            if maxLocal != minLocal:
                selected.append(maxLocal)
        else:
            selected.append(maxLocal)
            selected.append(minLocal)

    if selected:
        mustKeep[np.asarray(selected, dtype=np.int64)] = True

    return np.flatnonzero(mustKeep)


def _sliceSequenceLike(arr: Any, indices: np.ndarray) -> Any:
    if arr is None:
        return None
    if isinstance(arr, np.ndarray):
        return arr[indices]
    if isinstance(arr, list):
        return [arr[int(i)] for i in indices]
    if isinstance(arr, tuple):
        return tuple(arr[int(i)] for i in indices)
    return arr


def _applyDecimationToTrace(
    traceDict: dict[str, Any],
    maxPoints: int,
    lslScaled: float | None = None,
    uslScaled: float | None = None,
) -> dict[str, Any]:
    yRaw = traceDict.get('y')
    if yRaw is None:
        return traceDict

    yDecoded = _decodePlotlyArray(yRaw)
    try:
        yArr = np.asarray(yDecoded, dtype=float)
    except (TypeError, ValueError):
        return traceDict

    if yArr.ndim != 1:
        return traceDict

    n = yArr.size
    if n <= maxPoints:
        return traceDict

    preserveMask = np.zeros(n, dtype=bool)
    if lslScaled is not None and np.isfinite(lslScaled):
        preserveMask |= np.isfinite(yArr) & (yArr < lslScaled)
    if uslScaled is not None and np.isfinite(uslScaled):
        preserveMask |= np.isfinite(yArr) & (yArr > uslScaled)

    indices = decimateMinMaxIndices(yArr, maxPoints=maxPoints, preserveMask=preserveMask)
    if len(indices) >= n:
        return traceDict

    traceDict['y'] = _sliceSequenceLike(yDecoded, indices)

    for field in ('x', 'customdata', 'text'):
        rawVal = traceDict.get(field)
        if rawVal is None:
            continue
        decoded = _decodePlotlyArray(rawVal)
        if isinstance(decoded, (list, tuple, np.ndarray)) and len(decoded) == n:
            traceDict[field] = _sliceSequenceLike(decoded, indices)

    marker = traceDict.get('marker')
    if isinstance(marker, dict):
        for key in ('color', 'size', 'symbol', 'opacity'):
            rawVal = marker.get(key)
            if rawVal is None:
                continue
            decoded = _decodePlotlyArray(rawVal)
            if isinstance(decoded, (list, tuple, np.ndarray)) and len(decoded) == n:
                marker[key] = _sliceSequenceLike(decoded, indices)

    return traceDict


def _restyleHeatmapTrace(traceDict: dict[str, Any]):
    colorscale = traceDict.get('colorscale')
    if isinstance(colorscale, list):
        updated = []
        for stop in colorscale:
            if isinstance(stop, (list, tuple)) and len(stop) == 2:
                pos, col = stop
                colLow = str(col).strip().lower()
                if colLow == '#2b2d30':
                    updated.append([pos, '#f1f5f9'])
                elif colLow == '#1e88e5':
                    updated.append([pos, '#2563eb'])
                elif colLow == '#4c8dff':
                    updated.append([pos, '#93c5fd'])
                elif colLow == '#ffa726':
                    updated.append([pos, '#fdba74'])
                elif colLow == '#ef5350':
                    updated.append([pos, '#dc2626'])
                elif colLow == '#66bb6a':
                    updated.append([pos, '#22c55e'])
                else:
                    updated.append([pos, col])
            else:
                updated.append(stop)
        traceDict['colorscale'] = updated

    textfont = traceDict.setdefault('textfont', {})
    textfont['color'] = '#111827'

    textVal = traceDict.get('text')
    if isinstance(textVal, list):
        traceDict['text'] = [
            [
                cell.replace('rgba(255,255,255,0.75)', 'rgba(17,24,39,0.72)').replace('#8b8f99', '#6b7280')
                if isinstance(cell, str) else cell
                for cell in row
            ]
            if isinstance(row, list) else row
            for row in textVal
        ]

    colorbar = traceDict.get('colorbar')
    if isinstance(colorbar, dict):
        if isinstance(colorbar.get('title'), dict):
            colorbar['title'].setdefault('font', {})['color'] = LIGHT_TEXT
        colorbar.setdefault('tickfont', {})['color'] = LIGHT_TEXT


def _restyleAxis(axisDict: dict[str, Any]):
    if not isinstance(axisDict, dict):
        return
    axisDict['gridcolor'] = LIGHT_GRID
    axisDict['zerolinecolor'] = '#cbd5e1'
    axisDict['linecolor'] = '#cbd5e1'
    tickfont = axisDict.setdefault('tickfont', {})
    tickfont['color'] = LIGHT_TEXT
    title = axisDict.get('title')
    if isinstance(title, dict):
        title.setdefault('font', {})['color'] = LIGHT_TEXT


def _estimateHorizontalLegendRows(
    traces: list[dict[str, Any]],
    layout: dict[str, Any],
    expectedWidthPx: int,
) -> int:
    if layout.get('showlegend') is False:
        return 0

    legendNames: list[str] = []
    for trace in traces:
        if str(trace.get('type', 'scatter')).lower() == 'heatmap':
            continue
        if trace.get('showlegend') is False:
            continue
        legendNames.append(str(trace.get('name', '')))

    if not legendNames:
        return 0
    if len(legendNames) == 1 and layout.get('showlegend') is not True:
        return 0

    # Simulate Plotly's flowing horizontal row wrapping at 10px font
    availWidth = max(240.0, float(expectedWidthPx) - 36.0)
    rows = 1
    rowWidth = 0.0
    for name in legendNames:
        itemWidth = 38.0 + len(name) * 5.6
        if rowWidth > 0.0 and (rowWidth + itemWidth) > availWidth:
            rows += 1
            rowWidth = itemWidth
        else:
            rowWidth += itemWidth
    return rows


def _hasTopEdgeAnnotation(layout: dict[str, Any]) -> bool:
    for ann in layout.get('annotations', []) or []:
        if not isinstance(ann, dict):
            continue
        yref = str(ann.get('yref', ''))
        try:
            yVal = float(ann.get('y', 0.0))
        except (TypeError, ValueError):
            yVal = 0.0
        if 'domain' in yref and yVal >= 0.95:
            return True
    return False


def _fitHeaderAndLegendLayout(
    traces: list[dict[str, Any]],
    layout: dict[str, Any],
    baseHeight: int | None,
    expectedWidthPx: int,
):
    isHeatmap = any(str(t.get('type', '')).lower() == 'heatmap' for t in traces)
    xaxis = layout.get('xaxis')
    hasAngledTicks = isinstance(xaxis, dict) and bool(xaxis.get('tickangle'))

    title = layout.get('title')
    hasTitle = False
    if isinstance(title, str) and title.strip():
        title = {'text': title}
        layout['title'] = title
    if isinstance(title, dict) and str(title.get('text', '')).strip():
        hasTitle = True
        titleFont = title.setdefault('font', {})
        titleFont['color'] = LIGHT_TITLE
        titleFont['size'] = min(int(titleFont.get('size', 13)), 13 if expectedWidthPx >= 700 else 12)
        title['x'] = 0.01
        title['xanchor'] = 'left'
        title['y'] = 0.985
        title['yref'] = 'container'
        title['yanchor'] = 'top'

    margin = layout.setdefault('margin', {})
    if not isHeatmap:
        margin['r'] = min(int(margin.get('r', 18)), 16)
        margin['l'] = min(int(margin.get('l', 58)), 58)
        if not hasAngledTicks:
            margin['b'] = min(int(margin.get('b', 46)), 44)

    legendRows = _estimateHorizontalLegendRows(traces, layout, expectedWidthPx)

    if legendRows > 0:
        titleBlockPx = 24 if hasTitle else 4
        legendTopPx = titleBlockPx + 3
        legendHeightPx = legendRows * 19 + 8
        annBufferPx = 20 if _hasTopEdgeAnnotation(layout) else 12
        neededTop = legendTopPx + legendHeightPx + annBufferPx

        margin['t'] = neededTop
        extraTop = max(0, neededTop - 68)
        finalHeight = int(baseHeight + extraTop) if baseHeight is not None else max(340, 290 + extraTop)
        layout['height'] = finalHeight

        legend = layout.setdefault('legend', {})
        legend['orientation'] = 'h'
        legend['x'] = 0.01
        legend['xanchor'] = 'left'
        legend['yref'] = 'container'
        legend['yanchor'] = 'top'
        legend['y'] = round(max(0.55, 1.0 - (legendTopPx / float(finalHeight))), 4)
        legend['bgcolor'] = 'rgba(255, 255, 255, 0.94)'
        legend['bordercolor'] = '#d1d5db'
        legend['borderwidth'] = 1
        legFont = legend.setdefault('font', {})
        legFont['color'] = LIGHT_TEXT
        legFont['size'] = 10
    else:
        if hasTitle:
            margin['t'] = max(44, min(int(margin.get('t', 52)), 54))
        if baseHeight is not None:
            layout['height'] = int(baseHeight)
        legend = layout.get('legend')
        if isinstance(legend, dict):
            legend['bgcolor'] = 'rgba(255, 255, 255, 0.92)'
            legend['bordercolor'] = '#d1d5db'
            legend.setdefault('font', {})['color'] = LIGHT_TEXT


def syncFigureHeight(figDict: dict[str, Any], targetHeight: int):
    """
    Aligns a figure's total height to targetHeight (e.g. matching a side-by-side
    partner) while preserving the exact pixel offset of a container-anchored legend.
    """
    layout = figDict.get('layout')
    if not isinstance(layout, dict):
        return
    oldHeight = int(layout.get('height', targetHeight))
    if oldHeight == targetHeight or targetHeight <= 0:
        layout['height'] = int(targetHeight)
        return

    legend = layout.get('legend')
    if isinstance(legend, dict) and legend.get('yref') == 'container' and 'y' in legend:
        try:
            oldY = float(legend['y'])
            topOffsetPx = (1.0 - oldY) * float(oldHeight)
            legend['y'] = round(max(0.50, 1.0 - (topOffsetPx / float(targetHeight))), 4)
        except (TypeError, ValueError):
            pass

    layout['height'] = int(targetHeight)


def prepareFigureForReport(
    fig: go.Figure,
    maxPointsPerTrace: int = 1800,
    stripHoverData: bool = False,
    height: int | None = None,
    expectedWidth: int = 960,
    lslScaled: float | None = None,
    uslScaled: float | None = None,
) -> dict[str, Any]:
    """
    Converts a desktop dark-mode Plotly Figure into a lightweight, print-ready
    Light-theme Plotly JSON dict:
      - converts WebGL scattergl traces to vector SVG scatter (avoids 16-context Chromium limit),
      - applies Min-Max decimation on large Sequence traces while keeping 100% of fails,
      - adapts backgrounds, grids, fonts, legends, annotations, and heatmaps to Light theme,
      - prevents title/legend overlap and excess vertical whitespace.
    """
    figDict = copy.deepcopy(fig.to_plotly_json())
    traces = figDict.get('data', [])

    for trace in traces:
        tType = str(trace.get('type', 'scatter')).lower()

        if tType == 'scattergl':
            trace['type'] = 'scatter'

        if maxPointsPerTrace > 0 and _isSequenceLikeTrace(trace):
            _applyDecimationToTrace(
                trace,
                maxPoints=maxPointsPerTrace,
                lslScaled=lslScaled,
                uslScaled=uslScaled,
            )

        if tType == 'heatmap':
            _restyleHeatmapTrace(trace)
        else:
            marker = trace.get('marker')
            if isinstance(marker, dict) and 'color' in marker:
                origColor = marker['color']
                if isinstance(origColor, str) and origColor.strip().lower() in ('#ffd600', '#ffe600'):
                    marker['color'] = '#f59e0b'
                    marker['line'] = dict(color='#111827', width=1.1)
                else:
                    marker['color'] = _remapColor(origColor)

            line = trace.get('line')
            if isinstance(line, dict) and 'color' in line:
                line['color'] = _remapColor(line['color'])

            if 'fillcolor' in trace:
                trace['fillcolor'] = _remapColor(trace['fillcolor'])

        if stripHoverData:
            trace.pop('customdata', None)
            trace.pop('hovertext', None)
            trace.pop('hovertemplate', None)
            trace['hoverinfo'] = 'skip'

    layout = figDict.setdefault('layout', {})
    layout['paper_bgcolor'] = LIGHT_PAPER_BG
    layout['plot_bgcolor'] = LIGHT_PLOT_BG
    layout['autosize'] = True

    font = layout.setdefault('font', {})
    font['color'] = LIGHT_TEXT
    font.setdefault('family', 'Segoe UI, Arial, sans-serif')

    _fitHeaderAndLegendLayout(
        traces=traces,
        layout=layout,
        baseHeight=height,
        expectedWidthPx=expectedWidth,
    )

    for key in list(layout.keys()):
        if key.startswith('xaxis') or key.startswith('yaxis'):
            _restyleAxis(layout[key])

    for ann in layout.get('annotations', []) or []:
        if isinstance(ann, dict):
            annFont = ann.setdefault('font', {})
            if 'color' in annFont:
                annFont['color'] = _remapColor(annFont['color'])
            else:
                annFont['color'] = LIGHT_TEXT
            if 'bgcolor' in ann and str(ann['bgcolor']).lower().startswith('rgba(38'):
                ann['bgcolor'] = 'rgba(255, 255, 255, 0.90)'
            if 'bordercolor' in ann:
                ann['bordercolor'] = _remapColor(ann['bordercolor'])

    for shape in layout.get('shapes', []) or []:
        if isinstance(shape, dict):
            sLine = shape.get('line')
            if isinstance(sLine, dict) and 'color' in sLine:
                sLine['color'] = _remapColor(sLine['color'])

    return figDict