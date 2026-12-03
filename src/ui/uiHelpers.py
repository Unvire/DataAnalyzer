from typing import Iterable

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QListWidget, QMessageBox, QWidget,
    QFrame, QLabel, QProgressBar, QVBoxLayout
)

from src.dataSchemas import naturalSortKey
from src.ui.themeManager import ThemeManager


class CheckableRangeListWidget(QListWidget):
    """QListWidget supporting Shift + Left Click range checking (from-to)."""
    rangeCheckApplied = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lastClickedRow = -1

    def mousePressEvent(self, event):
        pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
        item = self.itemAt(pos)

        if (
            event.button() == Qt.MouseButton.LeftButton
            and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            and item
        ):
            currentRow = self.row(item)
            if self._lastClickedRow >= 0 and self._lastClickedRow != currentRow:
                anchorItem = self.item(self._lastClickedRow)
                targetState = anchorItem.checkState() if anchorItem else (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                start = min(self._lastClickedRow, currentRow)
                end = max(self._lastClickedRow, currentRow)

                self.blockSignals(True)
                for r in range(start, end + 1):
                    it = self.item(r)
                    if it:
                        it.setCheckState(targetState)
                self.blockSignals(False)

                self._lastClickedRow = currentRow
                self.setCurrentItem(item)
                self.rangeCheckApplied.emit()
                event.accept()
                return

        if item:
            self._lastClickedRow = self.row(item)
        super().mousePressEvent(event)


def getSelectedVariant(combo: QComboBox) -> str:
    data = combo.currentData()
    return str(data) if data else (combo.currentText() or 'All variants')


def populateVariantCombo(
    combo: QComboBox,
    variants: Iterable[str],
    singleTooltipPrefix: str = 'Single variant',
    multiTooltip: str = 'Filter by product variant.',
    preserveSelection: bool = True,
):
    previousKey = getSelectedVariant(combo) if preserveSelection else 'All variants'
    uniqueVariants = sorted({str(v) for v in variants if v}, key=naturalSortKey)

    combo.blockSignals(True)
    combo.clear()

    if len(uniqueVariants) == 1:
        sole = uniqueVariants[0]
        combo.addItem(sole, userData='All variants')
        combo.setCurrentIndex(0)
        combo.setToolTip(f'{singleTooltipPrefix}: {sole}')
    else:
        combo.addItem('All variants', userData='All variants')
        for variant in uniqueVariants:
            combo.addItem(variant, userData=variant)
        idx = combo.findData(previousKey) if preserveSelection else 0
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.setToolTip(multiTooltip)

    combo.blockSignals(False)


def exportDataFrameToCsv(
    parent: QWidget,
    df: pd.DataFrame,
    defaultFileName: str,
    dialogTitle: str = 'Export to CSV',
) -> str:
    """Opens Save File dialog and writes df as UTF-8-SIG CSV. Returns saved path or ''."""
    if df is None or df.empty:
        return ''

    filePath, _ = QFileDialog.getSaveFileName(
        parent,
        dialogTitle,
        defaultFileName,
        'CSV Files (*.csv);;All Files (*)',
    )
    if not filePath:
        return ''

    if not filePath.lower().endswith('.csv'):
        filePath += '.csv'

    try:
        df.to_csv(filePath, index=False, encoding='utf-8-sig')
    except OSError as exc:
        QMessageBox.critical(parent, 'Export Error', f'Could not save CSV file:\n{exc}')
        return ''

    return filePath


class ThemeSwitchOverlay(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName('themeSwitchOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.hide()

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._card = QFrame(self)
        self._card.setObjectName('themeSwitchCard')
        self._card.setFixedWidth(260)
        cardLayout = QVBoxLayout(self._card)
        cardLayout.setContentsMargins(18, 14, 18, 14)
        cardLayout.setSpacing(10)

        self._label = QLabel('Switching theme...', self._card)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._bar = QProgressBar(self._card)
        self._bar.setRange(0, 0)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(6)

        cardLayout.addWidget(self._label)
        cardLayout.addWidget(self._bar)
        layout.addWidget(self._card)

        self.applyTheme(ThemeManager.instance().theme)

    def applyTheme(self, mode: str):
        if mode == 'light':
            backdrop = 'rgba(15, 23, 42, 95)'
            cardBg, border, text = '#ffffff', '#d0d7de', '#1f2328'
            barBg, chunk = '#e5e7eb', '#2563eb'
        else:
            backdrop = 'rgba(15, 17, 21, 150)'
            cardBg, border, text = '#26282e', '#43454a', '#dfe1e5'
            barBg, chunk = '#35373c', '#3574f0'

        self.setStyleSheet(f'#themeSwitchOverlay {{ background-color: {backdrop}; }}')
        self._card.setStyleSheet(
            f'#themeSwitchCard {{ background-color: {cardBg}; border: 1px solid {border}; border-radius: 8px; }}'
        )
        self._label.setStyleSheet(
            f'color: {text}; font-size: 13px; font-weight: 600; background: transparent; border: none;'
        )
        self._bar.setStyleSheet(
            f'QProgressBar {{ background-color: {barBg}; border: none; border-radius: 3px; }}'
            f'QProgressBar::chunk {{ background-color: {chunk}; border-radius: 3px; }}'
        )

    def showOverlay(self, message: str = 'Switching theme...', mode: str | None = None):
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.applyTheme(mode or ThemeManager.instance().theme)
        self._label.setText(message)
        self.raise_()
        self.show()

    def hideOverlay(self):
        self.hide()