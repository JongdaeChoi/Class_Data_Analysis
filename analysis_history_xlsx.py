"""Persist named analysis properties in a hidden worksheet of the data workbook."""
from collections import defaultdict
import json

SHEET_NAME = "_분석_설정"
SIGNATURE = "Class_Data_Analysis:AnalysisProperties"
CHUNK_SIZE = 16000
MAX_CHUNKS = 32


def analysis_metadata_sheet(workbook):
    for name in workbook.sheetnames:
        if name.startswith(SHEET_NAME):
            sheet = workbook[name]
            if sheet.sheet_state != "visible" and sheet["A1"].value == SIGNATURE and sheet["B1"].value == 1:
                return sheet
    return None


def read_analysis_history(workbook):
    sheet = analysis_metadata_sheet(workbook)
    if sheet is None:
        return {}
    fragments = defaultdict(dict)
    invalid = set()
    for source, title, index, fragment in sheet.iter_rows(min_row=3, max_col=4, values_only=True):
        if not isinstance(source, str) or not isinstance(title, str) or not title:
            continue
        key = source, title
        if (type(index) is not int or not 0 <= index < MAX_CHUNKS
                or index in fragments[key] or not isinstance(fragment, str)):
            invalid.add(key)
            continue
        fragments[key][index] = fragment
    history = {}
    for key, parts in fragments.items():
        if key in invalid or key[0] not in workbook.sheetnames or not parts or max(parts) != len(parts) - 1:
            continue
        try:
            value = json.loads("".join(parts[index] for index in range(len(parts))))
        except (ValueError, RecursionError):
            continue
        if isinstance(value, dict) and all(isinstance(value.get(field), dict) for field in ("summary", "chart")):
            history[key] = value
    return history


def append_analysis(workbook, source, title, properties, previous=None):
    existing = read_analysis_history(workbook).get((source, title))
    if previous is None and existing is not None:
        raise ValueError("같은 시트에 이미 저장한 분석 이름입니다. 다른 이름을 입력해 주세요.")
    if previous is not None and existing != previous:
        raise ValueError("저장한 분석이 변경되었습니다. 파일을 다시 열어 주세요.")
    payload = json.dumps(properties, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(payload) > CHUNK_SIZE * MAX_CHUNKS:
        raise ValueError("분석 설정이 너무 커서 저장할 수 없습니다.")
    sheet = analysis_metadata_sheet(workbook)
    if sheet is None:
        sheet = workbook.create_sheet(SHEET_NAME)
        sheet.sheet_state = "hidden"
        sheet.append([SIGNATURE, 1])
        sheet.append(["시트", "분석 이름", "조각 번호", "분석 설정"])
    chunks = range(0, len(payload), CHUNK_SIZE)
    old_rows = [
        index for index, key in enumerate(sheet.iter_rows(min_row=3, max_col=2, values_only=True), 3)
        if key == (source, title)
    ] if previous is not None else []
    if sheet.max_row - len(old_rows) + len(chunks) > 1048576:
        raise ValueError("분석 설정이 엑셀 시트의 최대 행 수를 넘습니다.")
    if old_rows:
        first = old_rows[0]
        for row in reversed(old_rows):
            sheet.delete_rows(row)
        if first <= sheet.max_row:
            sheet.insert_rows(first, len(chunks))
    else:
        first = sheet.max_row + 1
    for index, offset in enumerate(chunks):
        row = first + index
        sheet.cell(row, 1, source).data_type = "s"
        sheet.cell(row, 2, title).data_type = "s"
        sheet.cell(row, 3, index)
        sheet.cell(row, 4, payload[offset:offset + CHUNK_SIZE]).data_type = "s"
