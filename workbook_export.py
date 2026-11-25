from io import BytesIO

import pandas as pd
from openpyxl.reader.excel import ExcelReader

from analysis_history_xlsx import append_analysis
from workbook import column_kind
from word_frequency_xlsx import write_word_metadata


class ExportWorkbookReader(ExcelReader):
    def __init__(self, content, sheet_name):
        super().__init__(BytesIO(content))
        self.sheet_name = sheet_name

    def read_worksheets(self):
        sheets = self.parser.sheets
        available = ((sheet, rel) for sheet, rel in self.parser.find_sheets() if rel.target in self.valid_files)
        for position, (sheet, rel) in enumerate(available):
            if sheet.name == self.sheet_name and rel.Type.endswith("/worksheet"):
                # Keep the original sheet index for workbook metadata and other sheets' defined names.
                self.parser.sheets = [candidate for candidate in sheets if candidate is not sheet]
                try:
                    super().read_worksheets()
                finally:
                    self.parser.sheets = sheets
                self.wb.create_sheet(sheet.name, position).sheet_state = sheet.state
                return
        super().read_worksheets()


def export_sheet(frame, sheet_name, date_formats, source_content, *, word_rules=None, analysis=None):
    reader = ExportWorkbookReader(source_content, sheet_name)
    try:
        reader.read()
    finally:
        reader.archive.close()
    workbook = reader.wb
    if sheet_name in workbook.sheetnames:
        old_sheet = workbook[sheet_name]
        position = workbook.index(old_sheet)
        sheet_state = old_sheet.sheet_state
        workbook.remove(old_sheet)
        sheet = workbook.create_sheet(sheet_name, position)
        sheet.sheet_state = sheet_state
    else:
        sheet = workbook.create_sheet(sheet_name)
    formats = [date_formats.get(name) if column_kind(series) == "날짜" else None
               for name, series in frame.items()]

    def write_cell(row, column, value, date_format=None):
        if isinstance(value, str):
            cell = sheet.cell(row, column, value)
            cell.data_type = "s"
        elif not pd.isna(value):
            cell = sheet.cell(row, column, value)
            if date_format is not None:
                cell.number_format = date_format

    for column, name in enumerate(frame.columns, 1):
        write_cell(1, column, name)
    for row_index, row in enumerate(frame.itertuples(index=False, name=None), 2):
        for column, (value, date_format) in enumerate(zip(row, formats), 1):
            write_cell(row_index, column, value, date_format)
        if row and all(pd.isna(value) for value in row):
            # Keep an explicit empty cell so Excel retains fully blank trailing rows.
            write_cell(row_index, 1, "")
    if word_rules is not None:
        write_word_metadata(workbook, sheet_name, frame, word_rules)
    if analysis is not None:
        append_analysis(workbook, sheet_name, *analysis)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
