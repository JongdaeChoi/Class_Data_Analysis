"""Store applied word-frequency settings and results in the same XLSX as the data."""
import json

from word_frequency import count_words, word_table


SHEET_NAME = "_단어빈도"
SIGNATURE = "Class_Data_Analysis:WordFrequency"
VERSION = 1
CHUNK_SIZE = 16000  # Stay within Excel's cell length even for supplementary Unicode characters.
MAX_ROWS = 1048576


def word_metadata_sheet(workbook):
    for name in workbook.sheetnames:
        if not name.startswith(SHEET_NAME):
            continue
        sheet = workbook[name]
        if sheet.sheet_state != "visible" and sheet["A1"].value == SIGNATURE and sheet["B1"].value == VERSION:
            return sheet
    return None


def read_word_rules(sheet, source_sheet):
    if sheet is None:
        return {}
    fragments = {}
    for name, index, fragment in sheet.iter_rows(min_row=3, max_col=3, values_only=True):
        if name != source_sheet:
            continue
        if type(index) is not int or index < 0 or index in fragments or not isinstance(fragment, str):
            return {}
        fragments[index] = fragment
    if not fragments or len(fragments) != max(fragments) + 1:
        return {}
    try:
        data = json.loads("".join(fragments[index] for index in range(len(fragments))))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    rules_by_column = {}
    for column, saved in data.items():
        if not isinstance(saved, dict) or not isinstance(saved.get("rules"), dict):
            continue
        rules = {}
        for original, rule in saved["rules"].items():
            if (not isinstance(rule, list) or len(rule) != 2 or not isinstance(rule[0], str)
                    or not rule[0] or type(rule[1]) is not bool):
                break
            rules[original] = (rule[0], rule[1])
        else:
            rules_by_column[column] = rules
    return rules_by_column


def write_word_metadata(workbook, source_sheet, frame, word_rules):
    sheet = word_metadata_sheet(workbook)
    if sheet is None and not word_rules:
        return

    # Do not regenerate or modify the snapshots belonging to other source sheets.
    rows = [] if sheet is None else [
        row for row in sheet.iter_rows(min_row=3, max_col=3, values_only=True)
        if row[0] is not None and row[0] != source_sheet
    ]
    if word_rules:
        snapshot = {}
        for column, rules in word_rules.items():
            result = word_table(count_words(frame[column]), rules)
            snapshot[column] = {"rules": rules, "frequencies": list(result.itertuples(index=False, name=None))}
        payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        rows.extend(
            (source_sheet, index // CHUNK_SIZE, payload[index:index + CHUNK_SIZE])
            for index in range(0, len(payload), CHUNK_SIZE)
        )
    if len(rows) + 2 > MAX_ROWS:
        raise ValueError("단어빈도 저장 결과가 엑셀 시트의 최대 행 수를 넘습니다.")

    if sheet is None:
        sheet = workbook.create_sheet(SHEET_NAME)
        sheet.sheet_state = "hidden"
    else:
        sheet.delete_rows(3, sheet.max_row)
    sheet["A1"], sheet["B1"] = SIGNATURE, VERSION
    sheet["A2"], sheet["B2"], sheet["C2"] = "시트", "조각 번호", "단어빈도 데이터"
    for row_index, (name, index, fragment) in enumerate(rows, 3):
        sheet.cell(row_index, 1, name).data_type = "s"
        sheet.cell(row_index, 2, index)
        sheet.cell(row_index, 3, fragment).data_type = "s"
