import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest

from src.reportBuilder import (
    PivotReportConfig,
    PlotsReportConfig,
    ReportBuilder,
    YieldReportConfig,
)
from src.reportTheme import decimateMinMaxIndices, prepareFigureForReport
from src.yieldParetoAnalyzer import YieldParetoAnalyzer


@pytest.fixture
def sampleMeasurements():
    rng = np.random.default_rng(42)
    n = 120
    vals = rng.normal(5.0, 0.03, size=n)
    vals[10] = 5.35  # high fail
    vals[55] = 4.65  # low fail
    dates = [f'2025/01/01 10:{i // 60:02d}:{i % 60:02d}' for i in range(n)]
    sns = [f'SN{1000 + i}' for i in range(n)]
    sites = ['1' if i % 2 == 0 else '2' for i in range(n)]
    variants = ['VAR_A' if i < 60 else 'VAR_B' for i in range(n)]

    df1 = pd.DataFrame({
        'Site': sites,
        'Variant': variants,
        'Value': vals,
        'LSL': [4.8] * n,
        'USL': [5.2] * n,
        'TestDate': dates,
        'SerialNumber': sns,
    })
    df2 = pd.DataFrame({
        'Site': sites,
        'Variant': variants,
        'Value': rng.normal(12.0, 0.05, size=n),
        'LSL': [11.5] * n,
        'USL': [12.5] * n,
        'TestDate': dates,
        'SerialNumber': sns,
    })
    return {'VDD_5V': df1, 'VDD_12V': df2}


def test_decimateMinMaxIndices_preservesAllOutliersAndExtrema():
    n = 10_000
    y = np.sin(np.linspace(0, 40, n))
    y[1234] = 9.5
    y[7777] = -8.2
    failMask = (y > 5.0) | (y < -5.0)

    idx = decimateMinMaxIndices(y, maxPoints=1000, preserveMask=failMask)
    assert len(idx) <= 1010
    assert 0 in idx
    assert (n - 1) in idx
    assert 1234 in idx
    assert 7777 in idx
    assert np.all(np.diff(idx) > 0)


def test_prepareFigureForReport_convertsScatterglToSvgAndLightTheme():
    n = 4000
    y = np.zeros(n)
    y[500] = 10.0  # outlier above USL=1.0
    fig = go.Figure(
        data=[
            go.Scattergl(
                x=list(range(n)),
                y=y,
                mode='markers',
                name='Site 1',
                marker=dict(color='#4c8dff'),
                customdata=[['SN'] for _ in range(n)],
            )
        ]
    )
    fig.update_layout(paper_bgcolor='#1e1f22', plot_bgcolor='#26282e')

    rep = prepareFigureForReport(
        fig,
        maxPointsPerTrace=400,
        stripHoverData=True,
        lslScaled=-1.0,
        uslScaled=1.0,
    )
    trace = rep['data'][0]
    assert trace['type'] == 'scatter'
    assert len(trace['y']) <= 410
    assert 10.0 in trace['y']
    assert 'customdata' not in trace
    assert rep['layout']['paper_bgcolor'] == '#ffffff'
    assert rep['layout']['plot_bgcolor'] == '#fafbfc'


def test_buildPlotsReport_msaInLimitsAndSnTable(sampleMeasurements):
    builder = ReportBuilder(maxWorkers=2)

    # 1. Customer MSA + In-Limits Only
    cfgMsa = PlotsReportConfig(
        title='Customer MSA Package',
        notes='Line 2 qualification',
        selectedTests=['VDD_5V', 'VDD_12V'],
        chartTypes=['Sequence', 'Capability (Histogram)'],
        metricsMode='msa',
        inLimitsOnly=True,
    )
    built = builder.buildPlotsReport(sampleMeasurements, cfgMsa, includePdfHtml=True)
    assert built.sectionCount == 2
    assert built.chartCount == 4
    assert 'Customer MSA Package' in built.htmlInteractive
    assert 'In-Limits Evaluation' in built.htmlInteractive
    assert '2 outlier(s) excluded' in built.htmlInteractive
    assert built.htmlForPdf is not None
    assert 'plotly.min.js' in built.htmlForPdf

    # 2. Isolated Serial Number report with measurement table
    cfgSn = PlotsReportConfig(
        title='Golden Unit Trace',
        selectedTests=['VDD_5V'],
        chartTypes=['Sequence'],
        metricsMode='full',
        snQuery='SN1010, SN1055',
        onlySn=True,
        includeSnTable=True,
    )
    builtSn = builder.buildPlotsReport(sampleMeasurements, cfgSn, includePdfHtml=False)
    assert 'SN1010' in builtSn.htmlInteractive
    assert 'SN1055' in builtSn.htmlInteractive
    assert 'Tracked Serial Numbers (2 matching row(s))' in builtSn.htmlInteractive
    assert 'FAIL' in builtSn.htmlInteractive


def test_buildYieldAndPivotReports(sampleMeasurements):
    builder = ReportBuilder(maxWorkers=2)

    # Yield & Pareto report
    yAnalyzer = YieldParetoAnalyzer()
    yRes = yAnalyzer.analyze(sampleMeasurements)
    yBuilt = builder.buildYieldReport(
        result=yRes,
        visibleSummaryDf=yRes.summaryDf,
        config=YieldReportConfig(
            title='Batch Yield Summary',
            chartModes=['Defect Pareto (Fails)', 'Weakest Capability (Ppk)'],
            excludedTests=['SETUP_STEP'],
        ),
        includePdfHtml=True,
    )
    assert yBuilt.chartCount == 2
    assert 'Batch Yield Summary' in yBuilt.htmlInteractive
    assert 'SETUP_STEP' in yBuilt.htmlInteractive
    assert yBuilt.htmlForPdf is not None

    # Pivot report
    pBuilt = builder.buildPivotReport(
        activeMeasurements=sampleMeasurements,
        config=PivotReportConfig(
            title='Variant Comparison Pivot',
            selectedTests=['VDD_5V', 'VDD_12V'],
            heatmapMetrics=['Centering Offset (%)', 'Ppk'],
            includeOverlay=True,
            rowMode='Variant',
        ),
        includePdfHtml=True,
    )
    assert pBuilt.chartCount == 3
    assert 'Variant Comparison Pivot' in pBuilt.htmlInteractive
    assert 'VAR_A' in pBuilt.htmlInteractive
    assert 'VAR_B' in pBuilt.htmlInteractive

def test_reportBuilder_variantSplitBreakdownAndYieldByVariant(sampleMeasurements):
    builder = ReportBuilder(maxWorkers=2)

    # 1. Per-variant breakdown table inside combined card
    cfgCombined = PlotsReportConfig(
        title='Combined Variants',
        selectedTests=['VDD_5V'],
        chartTypes=['Sequence'],
        variant='All variants',
        splitByVariant=False,
        includeVariantBreakdown=True,
    )
    repCombined = builder.buildPlotsReport(sampleMeasurements, cfgCombined)
    assert 'Per-Variant Breakdown (2 variants)' in repCombined.htmlInteractive
    assert 'All (VAR_A, VAR_B)' in repCombined.htmlInteractive

    # 2. Split by Variant expands 1 test -> 2 dedicated sections
    cfgSplit = PlotsReportConfig(
        title='Split Variants',
        selectedTests=['VDD_5V'],
        chartTypes=['Sequence'],
        variant='All variants',
        splitByVariant=True,
    )
    repSplit = builder.buildPlotsReport(sampleMeasurements, cfgSplit)
    assert repSplit.sectionCount == 2
    assert 'VDD_5V [VAR_A]' in repSplit.htmlInteractive
    assert 'VDD_5V [VAR_B]' in repSplit.htmlInteractive

    # 3. Yield report includes Yield & Failures by Variant table
    yRes = YieldParetoAnalyzer().analyze(sampleMeasurements)
    repYield = builder.buildYieldReport(
        result=yRes,
        visibleSummaryDf=yRes.summaryDf,
        config=YieldReportConfig(title='Batch Yield'),
        measurements=sampleMeasurements,
    )
    assert 'Yield &amp; Failures by Variant (2 variants)' in repYield.htmlInteractive
    assert 'VAR_A' in repYield.htmlInteractive
    assert 'VAR_B' in repYield.htmlInteractive