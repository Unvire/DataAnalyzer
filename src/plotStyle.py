import colorsys

import plotly.graph_objects as go


BG_COLOR = '#1e1f22'
PLOT_BG_COLOR = '#26282e'
GRID_COLOR = '#35373c'
TEXT_COLOR = '#dfe1e5'
MUTED_TEXT_COLOR = '#9da0a8'

LSL_COLOR = '#ef5350'
USL_COLOR = '#ffa726'
OK_COLOR = '#66bb6a'
WARN_COLOR = '#ffa726'
BAD_COLOR = '#ef5350'
HIGHLIGHT_SN_COLOR = '#ffe600'

SITE_PALETTE = [
    '#4c8dff',
    '#26c6da',
    '#ab47bc',
    '#ffca28',
    '#ec407a',
    '#66bb6a',
    '#ff7043',
    '#8d6e63',
]


def getPaletteColor(idx: int) -> str:
    if idx < len(SITE_PALETTE):
        return SITE_PALETTE[idx]

    step = idx - len(SITE_PALETTE) + 1
    hue = ((step * 137.508) % 360.0) / 360.0
    lightness = 0.56 + (step % 3) * 0.08
    saturation = 0.75 if step % 2 == 0 else 0.88
    r, g, b = colorsys.hls_to_rgb(hue, lightness, saturation)
    return f'#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}'


def createEmptyFigure(message: str) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(
        paper_bgcolor=BG_COLOR,
        plot_bgcolor=BG_COLOR,
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        annotations=[
            dict(
                text=message.replace('\n', '<br>'),
                xref='paper',
                yref='paper',
                x=0.5,
                y=0.5,
                showarrow=False,
                font=dict(size=14, color=MUTED_TEXT_COLOR),
            )
        ],
    )
    return fig


def makeUniqueShortLabels(names:list[str], maxLen:int=32, keepTail:bool=False) -> list[str]:
    counts: dict[str, int] = {}
    labels: list[str] = []
    tailLen = 14
    headLen = max(8, maxLen - tailLen - 1)

    for name in names:
        if len(name) <= maxLen:
            short = name
        elif keepTail:
            short = f'{name[:headLen]}…{name[-tailLen:]}'
        else:
            short = f'{name[:maxLen - 1]}…'
        counts[short] = counts.get(short, 0) + 1
        labels.append(f'{short} ({counts[short]})' if counts[short] > 1 else short)
    return labels