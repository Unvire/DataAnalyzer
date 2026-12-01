from typing import Iterable

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QListWidget,
    QMessageBox,
    QWidget,
)

from src.dataSchemas import naturalSortKey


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