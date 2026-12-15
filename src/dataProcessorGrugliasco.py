from datetime import datetime

from src.dataProcessorAbstract import AbstractDataProcessor
from src.dataSchemas import DEFAULT_VARIANT


class GrugliascoDataProcessor(AbstractDataProcessor):
    FILE_EXTENSIONS = ['txt']
    OUTPUT_DATETIME_FORMAT = '%Y/%m/%d %H:%M:%S'

    def getLogDateTime(self, fileNameNoExtension:str) -> str:
        _, _, date, time, *_ = fileNameNoExtension.split('][')
        cleanDate = date.replace('-', '')
        cleanTime = time.replace('-', '')
        parsed = datetime.strptime(f'{cleanDate}{cleanTime}', '%Y%m%d%H%M%S')
        return parsed.strftime(self.OUTPUT_DATETIME_FORMAT)

    def processLogFile(self, filePath:str, testTime:str):
        with open(filePath, 'r', encoding='utf-8', errors='replace') as file:
            fileLines = file.readlines()[:-3]

        try:
            site = self._getSiteFromHeader(fileLines)
            serialNumber = self._getSerialNumberFromHeader(fileLines)
        except (TypeError, ValueError):
            return

        variant = self._getVariantFromHeader(fileLines)

        for line in fileLines:
            try:
                self._processFileLine(line, site, testTime, serialNumber, variant)
            except ValueError:
                pass

    def _getSiteFromHeader(self, fileLines:list[str]) -> str:
        return self._getValueFromFileLine(fileLines, 'test socket index')

    def _getSerialNumberFromHeader(self, fileLines:list[str]) -> str:
        return self._getValueFromFileLine(fileLines, 'uut serial number')

    def _getVariantFromHeader(self, fileLines:list[str]) -> str:
        try:
            variant = self._getValueFromFileLine(fileLines, 'part number')
            return variant if variant else DEFAULT_VARIANT
        
        except ValueError:
            return DEFAULT_VARIANT

    def _getValueFromFileLine(self, fileLines:list[str], parameterName:str) -> str:
        for line in fileLines:
            if line.lower().startswith(parameterName):
                _, value, *_ = line.split(',')
                return value.strip()
        raise ValueError(f'Missing header parameter: {parameterName}')

    def _processFileLine(self, fileLine:str, site:str, testTime:str, serialNumber:str, variant:str = DEFAULT_VARIANT):
        _, testName, _, _, _, _, _, measuredValue, _, _, lowerLimit, upperLimit, *_ = fileLine.split(',')

        try:
            low = float(lowerLimit)
        except ValueError:
            low = -1e16

        try:
            high = float(upperLimit)
        except ValueError:
            high = 1e16

        if (low == 0 and high == 0) or (low == -1e16 and high == 1e16):
            return
        self._appendScalarRow(testName, site, measuredValue, low, high, testTime, serialNumber, variant=variant)