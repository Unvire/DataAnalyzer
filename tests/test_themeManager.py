import plotly.graph_objects as go
import pytest
from PySide6.QtWidgets import QApplication

from src.ui.themeManager import ThemeManager, applyLightThemeToDesktopFigure


@pytest.fixture(scope='module')
def qtApp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_themeManager_togglesAndEmitsSignal(qtApp):
    tm = ThemeManager.instance()
    orig = tm.theme
    received: list[str] = []
    tm.themeChanged.connect(received.append)

    try:
        tm.setTheme('dark', persist=False)
        received.clear()

        tm.setTheme('light', persist=False)
        assert tm.isLight() is True
        assert tm.colors().windowBg == '#f3f5f8'
        assert '#ffffff' in tm.getStylesheet()
        assert received == ['light']

        tm.setTheme('dark', persist=False)
        assert tm.isLight() is False
        assert tm.colors().windowBg == '#1e1f22'
        assert received == ['light', 'dark']
    finally:
        tm.themeChanged.disconnect(received.append)
        tm.setTheme(orig, persist=False)


def test_applyLightThemeToDesktopFigure_keepsScatterglAndRemapsColors():
    fig = go.Figure(
        data=[
            go.Scattergl(
                x=[1, 2, 3],
                y=[10.0, 20.0, 30.0],
                mode='markers',
                name='Site 1',
                marker=dict(color='#4c8dff'),
            ),
            go.Scatter(
                x=[1, 2, 3],
                y=[15.0, 20.0, 25.0],
                mode='lines',
                name='Overall Fit',
                line=dict(color='#ffffff'),
            ),
        ]
    )
    fig.update_layout(
        paper_bgcolor='#1e1f22',
        plot_bgcolor='#26282e',
        title=dict(text='Test', font=dict(color='#dfe1e5')),
    )

    light = applyLightThemeToDesktopFigure(fig)

    # Original dark figure remains untouched
    assert fig.layout.paper_bgcolor == '#1e1f22'
    assert fig.data[1].line.color == '#ffffff'

    # Light copy preserves scattergl and remaps colors
    assert light.data[0].type == 'scattergl'
    assert light.data[0].marker.color == '#2563eb'
    assert light.data[1].line.color == '#111827'
    assert light.layout.paper_bgcolor == '#ffffff'
    assert light.layout.plot_bgcolor == '#fafbfc'
    assert light.layout.title.font.color == '#111827'