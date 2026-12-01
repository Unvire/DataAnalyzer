import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from src.ui.widgets.reportDialogs import PivotReportDialog, PlotsReportDialog, YieldReportDialog
from src.yieldParetoAnalyzer import YieldParetoAnalyzer


@pytest.fixture(scope='module')
def qtApp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def demoMeasurements():
    df1 = pd.DataFrame({
        'Site': ['1', '2', '1', '2'],
        'Variant': ['VAR_A', 'VAR_A', 'VAR_B', 'VAR_B'],
        'Value': [5.0, 5.02, 5.45, 5.01],  # 1 fail
        'LSL': [4.8] * 4,
        'USL': [5.2] * 4,
        'TestDate': [f'2025/01/01 10:00:0{i}' for i in range(4)],
        'SerialNumber': ['SN1', 'SN2', 'SN3', 'SN4'],
    })
    df2 = pd.DataFrame({
        'Site': ['1', '2', '1', '2'],
        'Variant': ['VAR_A', 'VAR_A', 'VAR_B', 'VAR_B'],
        'Value': [12.0, 12.01, 11.99, 12.02],
        'LSL': [11.5] * 4,
        'USL': [12.5] * 4,
        'TestDate': [f'2025/01/01 10:00:0{i}' for i in range(4)],
        'SerialNumber': ['SN1', 'SN2', 'SN3', 'SN4'],
    })
    return {'VDD_5V': df1, 'VDD_12V': df2}


def test_plotsReportDialog_presetsAndConfig(qtApp, demoMeasurements):
    dlg = PlotsReportDialog(
        measurements=demoMeasurements,
        currentTestName='VDD_5V',
        currentOptions={'site': 'All sites', 'variant': 'All variants', 'limitsMode': 'All', 'orderBy': 'Date'},
        currentLimitSets=[],
        processorType='SPEA',
    )

    # Default MSA preset
    cfg = dlg.getConfig()
    assert cfg.selectedTests == ['VDD_5V', 'VDD_12V']
    assert cfg.chartTypes == ['Sequence', 'Capability (Histogram)']
    assert cfg.metricsMode == 'msa'
    assert dlg.getOutputFormat() == 'both'

    # Switch to In-Limits preset
    dlg._applyPreset('in_limits')
    cfgTrim = dlg.getConfig()
    assert cfgTrim.inLimitsOnly is True

    # Quick select failing tests
    dlg._selectFailingTests()
    assert dlg.getConfig().selectedTests == ['VDD_5V']


def test_yieldAndPivotReportDialogs_buildConfigs(qtApp, demoMeasurements):
    res = YieldParetoAnalyzer().analyze(demoMeasurements)
    yCtx = {
        'result': res,
        'visibleDf': res.summaryDf,
        'chartMode': 'Defect Pareto (Fails)',
        'topN': 20,
        'site': 'All sites',
        'variant': 'All variants',
        'limitsMode': 'All',
        'splitMultiLimits': False,
        'excludedTests': ['SETUP'],
    }
    yDlg = YieldReportDialog(yCtx, processorType='SPEA')
    yCfg = yDlg.getConfig()
    assert yCfg.chartModes == ['Defect Pareto (Fails)']
    assert yCfg.excludedTests == ['SETUP']

    pCtx = {
        'activeMeasurements': demoMeasurements,
        'selectedTests': ['VDD_5V', 'VDD_12V'],
        'viewMode': 'Heatmap: Variant × Test',
        'metric': 'Centering Offset (%)',
        'overlayColorBy': 'Test (Position)',
        'rowMode': 'Variant',
        'variant': 'All variants',
        'limitsMode': 'All',
        'minSamples': 1,
        'splitMultiLimits': True,
        'isCxCy': False,
    }
    pDlg = PivotReportDialog(pCtx, processorType='SPEA')
    pCfg = pDlg.getConfig()
    assert pCfg.heatmapMetrics == ['Centering Offset (%)']
    assert pCfg.rowMode == 'Variant'
    assert pCfg.includeTables is True