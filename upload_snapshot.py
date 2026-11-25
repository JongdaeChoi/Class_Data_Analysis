"""Save an untouched upload verbatim when it reopens as the same working sheet."""
from hashlib import sha256
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException

from saved_workbooks import save_workbook, saved_workbook_stamp
from workbook import open_excel
from worksheet_snapshot import write_sheet_snapshot


def write_first_upload_snapshot(root, name, sheet, frame, formats, base):
    try:
        with open_excel(base, saved=True) as workbook:
            saved_frame, saved_formats = workbook.read_with_view(sheet)
    except (BadZipFile, InvalidFileException, KeyError, OSError, SyntaxError, ValueError):
        # A file that can't pass the copy check still uses the regular export.
        pass
    else:
        if saved_formats == formats and saved_frame.equals(frame):
            saved = save_workbook(name, base, expected_stamp=None, root=root)
            return saved, saved_workbook_stamp(saved, root=root), sha256(base).digest()

    return write_sheet_snapshot(root, name, sheet, None, frame, formats, base, word_rules={})
