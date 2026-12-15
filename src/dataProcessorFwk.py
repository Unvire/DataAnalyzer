from datetime import datetime
import os
import re

from src.dataProcessorAbstract import AbstractDataProcessor
from src.dataSchemas import DEFAULT_VARIANT


class FwkDataProcessor(AbstractDataProcessor):
    FILE_EXTENSIONS = ['csv']
    OUTPUT_DATETIME_FORMAT = '%Y/%m/%d %H:%M:%S'

    BEC_FILENAME_VARIANT_RE = re.compile(
        r'^.+\s-\s(.+?)_(?:PASS(?:ED)?|FAIL(?:ED)?)',
        re.IGNORECASE,
    )
    NON_VARIANT_HEADER_KEYS = {
        '',
        'operator',
        'uut serial number',
        'test socket index',
        'station id',
        'status',
        'date',
        'time',
        'sequence',
    }

    def processLogFile(self, filePath:str, testTime:str):
        with open(filePath, 'r', encoding='utf-8', errors='replace') as file:
            fileLines = file.readlines()[:-3]

        site = self._getSiteFromHeader(fileLines)
        serialNumber = self._getSerialNumberFromHeader(fileLines)
        variant = self._getVariant(fileLines, filePath)

        for line in fileLines:
            try:
                self._processFileLine(line, site, testTime, serialNumber, variant)
            except ValueError:
                pass

    def _formatDateTime(self, dateStr:str, timeStr:str) -> str:
        parsed = datetime.strptime(f'{dateStr}{timeStr}', '%Y%m%d%H%M%S')
        return parsed.strftime(self.OUTPUT_DATETIME_FORMAT)

    def getLogDateTime(self, fileNameNoExtension:str) -> str:
        fwkNamePattern = r'^\d{8}_\d{6}_BF'
        testStandIpsesNamePattern = r'^.+\d{6}_\d{8}_[Pp|Ff]'
        chineseTeststandNamePattern = r'^\d{8}_\d{6}_'
        chineseTeststandNamePattern2 = r'^UUT\d+_\d{8}_\d{6}_'

        if re.match(fwkNamePattern, fileNameNoExtension):
            date, time, *_ = fileNameNoExtension.split('_')
        elif re.match(testStandIpsesNamePattern, fileNameNoExtension):
            *_, time, date, _ = fileNameNoExtension.split('_')
        elif re.match(chineseTeststandNamePattern, fileNameNoExtension):
            date, time, *_ = fileNameNoExtension.split('_')
        elif re.match(chineseTeststandNamePattern2, fileNameNoExtension):
            _, date, time, *_ = fileNameNoExtension.split('_')
        else:
            raise ValueError(f'Unrecognized FWK filename format: {fileNameNoExtension}')

        return self._formatDateTime(date, time)

    def _getSiteFromHeader(self, fileLines:list[str]) -> str:
        return self._getValueFromFileLine(fileLines, 'test socket index')

    def _getSerialNumberFromHeader(self, fileLines:list[str]) -> str:
        return self._getValueFromFileLine(fileLines, 'uut serial number')

    def _getVariant(self, fileLines:list[str], filePath:str='') -> str:
        headerSlice = fileLines[:20]

        # 1. FWK explicit header: "Product ID;{variant}"
        for line in headerSlice:
            if line.lower().startswith('product id;'):
                parts = line.split(';')
                if len(parts) >= 2 and parts[1].strip():
                    return parts[1].strip()

        # 2. TestStand BEC filename: "{prefix} - {variant}_{PASS|FAIL}.csv"
        if filePath:
            fileNameNoExt = os.path.splitext(os.path.basename(filePath))[0]
            match = self.BEC_FILENAME_VARIANT_RE.match(fileNameNoExt)
            if match:
                becVariant = match.group(1).strip()
                if becVariant:
                    return becVariant

        # 3. TestStand IPSES header: "Sequence Name;{variant};;;;;;;;;"
        for line in headerSlice:
            if line.lower().startswith('sequence name;'):
                parts = line.split(';')
                if len(parts) >= 2 and parts[1].strip():
                    return parts[1].strip()

        # 4. FWK fallback: second line, second semicolon-separated field
        if len(fileLines) >= 2 and ';' in fileLines[1]:
            parts = fileLines[1].split(';')
            if len(parts) >= 2:
                key = parts[0].strip().lower()
                val = parts[1].strip()
                if key not in self.NON_VARIANT_HEADER_KEYS and val:
                    return val

        return DEFAULT_VARIANT

    def _getValueFromFileLine(self, fileLines:list[str], parameterName:str) -> str:
        for line in fileLines:
            if line.lower().startswith(parameterName):
                _, value, *_ = line.split(';')
                return value.strip()
        raise ValueError(f'Missing header parameter: {parameterName}')

    def _processFileLine(self, fileLine:str, site:str, testTime:str, serialNumber:str, variant:str=DEFAULT_VARIANT):
        _, testName, *_, measuredValue, _, lowerLimit, upperLimit, _ = fileLine.split(';')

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