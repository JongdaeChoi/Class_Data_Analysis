import hashlib

from workbook_export import export_sheet
from saved_workbooks import save_workbook, saved_workbook_stamp


def write_sheet_snapshot(root, name, sheet, stamp, frame, formats, base, *, word_rules=None, analysis=None):
    content = export_sheet(frame, sheet, formats, base, word_rules=word_rules, analysis=analysis)
    saved = save_workbook(name, content, expected_stamp=stamp, root=root)
    return saved, saved_workbook_stamp(saved, root=root), hashlib.sha256(content).digest()
