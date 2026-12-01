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

_HEATMAP_COLOR_MAP = {
    '#2b2d30': '#f1f5f9',
    '#1e88e5': '#2563eb',
    '#4c8dff': '#93c5fd',
    '#ffa726': '#fdba74',
    '#ef5350': '#dc2626',
    '#66bb6a': '#22c55e',
}


def remapColor(color: Any) -> Any:
    if isinstance(color, str):
        return LIGHT_PALETTE_MAP.get(color.strip().lower(), color)
    if isinstance(color, (list, tuple)):
        return [remapColor(c) for c in color]
    return color


def remapHeatmapColorscale(cs: Any) -> Any:
    if not isinstance(cs, (list, tuple)):
        return cs
    updated = []
    for stop in cs:
        if isinstance(stop, (list, tuple)) and len(stop) == 2:
            pos, col = stop
            colLow = str(col).strip().lower()
            updated.append([pos, _HEATMAP_COLOR_MAP.get(colLow, col)])
        else:
            updated.append(stop)
    return updated


def restyleHeatmapText(textVal: Any) -> Any:
    if not isinstance(textVal, (list, tuple)):
        return textVal
    return [
        [
            cell.replace('rgba(255,255,255,0.75)', 'rgba(17,24,39,0.72)').replace('#8b8f99', '#6b7280')
            if isinstance(cell, str) else cell
            for cell in row
        ]
        if isinstance(row, (list, tuple)) else row
        for row in textVal
    ]


def _restyleTraceForLight(traceDict: dict[str, Any], *, copyContainers: bool = False) -> dict[str, Any]:
    t = dict(traceDict) if copyContainers else traceDict
    tType = str(t.get('type', 'scatter')).lower()

    if tType == 'heatmap':
        if 'colorscale' in t:
            t['colorscale'] = remapHeatmapColorscale(t['colorscale'])

        tf = dict(t.get('textfont') or {})
        tf['color'] = '#111827'
        t['textfont'] = tf

        if 'text' in t and t['text'] is not None:
            t['text'] = restyleHeatmapText(t['text'])

        if isinstance(t.get('colorbar'), dict):
            cb = copy.deepcopy(t['colorbar']) if copyContainers else t['colorbar']
            if isinstance(cb.get('title'), dict):
                cb['title'].setdefault('font', {})['color'] = LIGHT_TEXT
            cb.setdefault('tickfont', {})['color'] = LIGHT_TEXT
            t['colorbar'] = cb
        return t

    if isinstance(t.get('marker'), dict):
        m = dict(t['marker']) if copyContainers else t['marker']
        mColor = m.get('color')
        if isinstance(mColor, str) and mColor.strip().lower() in ('#ffd600', '#ffe600'):
            m['color'] = '#f59e0b'
            if m.get('symbol') == 'circle-open':
                ml = dict(m.get('line') or {})
                ml['color'] = '#d97706'
                m['line'] = ml
            else:
                m['line'] = {'color': '#111827', 'width': 1.1}
        elif mColor is not None:
            m['color'] = remapColor(mColor)

        if isinstance(m.get('line'), dict) and 'color' in m['line']:
            ml = dict(m['line']) if copyContainers else m['line']
            ml['color'] = remapColor(ml['color'])
            m['line'] = ml
        t['marker'] = m

    if isinstance(t.get('line'), dict) and 'color' in t['line']:
        ln = dict(t['line']) if copyContainers else t['line']
        ln['color'] = remapColor(ln['color'])
        t['line'] = ln

    if 'fillcolor' in t and t['fillcolor'] is not None:
        t['fillcolor'] = remapColor(t['fillcolor'])

    return t


def _restyleAxis(axisDict: dict[str, Any]):
    if not isinstance(axisDict, dict):
        return
    axisDict['gridcolor'] = LIGHT_GRID
    axisDict['zerolinecolor'] = '#cbd5e1'
    axisDict['linecolor'] = '#cbd5e1'
    axisDict.setdefault('tickfont', {})['color'] = LIGHT_TEXT
    title = axisDict.get('title')
    if isinstance(title, dict):
        title.setdefault('font', {})['color'] = LIGHT_TEXT


def _restyleLayoutCommon(layout: dict[str, Any]):
    layout['paper_bgcolor'] = LIGHT_PAPER_BG
    layout['plot_bgcolor'] = LIGHT_PLOT_BG
    layout.setdefault('font', {})['color'] = LIGHT_TEXT

    for key, val in layout.items():
        if (key.startswith('xaxis') or key.startswith('yaxis')) and isinstance(val, dict):
            _restyleAxis(val)

    for ann in layout.get('annotations') or []:
        if isinstance(ann, dict):
            annFont = ann.setdefault('font', {})
            annFont['color'] = remapColor(annFont['color']) if 'color' in annFont else LIGHT_TEXT
            if 'bgcolor' in ann and str(ann['bgcolor']).lower().startswith('rgba(38'):
                ann['bgcolor'] = 'rgba(255, 255, 255, 0.92)'
            if 'bordercolor' in ann:
                ann['bordercolor'] = remapColor(ann['bordercolor'])

    for shp in layout.get('shapes') or []:
        if isinstance(shp, dict):
            sLine = shp.get('line')
            if isinstance(sLine, dict) and 'color' in sLine:
                sLine['color'] = remapColor(sLine['color'])


def applyLightThemeToFigDict(rawFigDict: dict[str, Any]) -> dict[str, Any]:
    """
    Fast shallow-copy Light theme conversion for interactive desktop Plotly views.
    Preserves scattergl, full data arrays (without copying them), and hover templates.
    Never mutates rawFigDict.
    """
    newTraces = [_restyleTraceForLight(trace, copyContainers=True) for trace in rawFigDict.get('data', [])]
    layout = copy.deepcopy(rawFigDict.get('layout') or {})
    _restyleLayoutCommon(layout)

    title = layout.get('title')
    if isinstance(title, dict) and title.get('text'):
        title.setdefault('font', {})['color'] = LIGHT_TITLE

    legend = layout.get('legend')
    if isinstance(legend, dict):
        legend['bgcolor'] = 'rgba(255, 255, 255, 0.92)'
        legend['bordercolor'] = '#d1d5db'
        legend.setdefault('font', {})['color'] = LIGHT_TEXT

    return {'data': newTraces, 'layout': layout}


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

    if yArr.ndim != 1 or yArr.size <= maxPoints:
        return traceDict

    n = yArr.size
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
    Light-theme Plotly JSON dict (vector SVG, Min-Max decimation, container-anchored legend).
    """
    figDict = copy.deepcopy(fig.to_plotly_json())
    traces = figDict.get('data', [])

    for trace in traces:
        if str(trace.get('type', 'scatter')).lower() == 'scattergl':
            trace['type'] = 'scatter'

        if maxPointsPerTrace > 0 and _isSequenceLikeTrace(trace):
            _applyDecimationToTrace(
                trace,
                maxPoints=maxPointsPerTrace,
                lslScaled=lslScaled,
                uslScaled=uslScaled,
            )

        _restyleTraceForLight(trace, copyContainers=False)

        if stripHoverData:
            trace.pop('customdata', None)
            trace.pop('hovertext', None)
            trace.pop('hovertemplate', None)
            trace['hoverinfo'] = 'skip'

    layout = figDict.setdefault('layout', {})
    layout['autosize'] = True
    layout.setdefault('font', {}).setdefault('family', 'Segoe UI, Arial, sans-serif')
    _restyleLayoutCommon(layout)

    _fitHeaderAndLegendLayout(
        traces=traces,
        layout=layout,
        baseHeight=height,
        expectedWidthPx=expectedWidth,
    )
    return figDict