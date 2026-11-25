"""Refresh sparse, same-type edits in an existing saved worksheet."""
from hashlib import sha256
from io import BytesIO
from math import isfinite
from numbers import Real
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.compat.strings import safe_string
from openpyxl.utils.cell import get_column_letter
from pandas.api.types import is_bool_dtype

from saved_workbooks import save_workbook, saved_workbook_stamp
from workbook_updates import MAIN_NS, rewrite_parts
from worksheet_snapshot import write_sheet_snapshot

try:
    from lxml import etree
except ImportError:
    etree = None

MAX_CELL_UPDATES = 128
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
SHEET_NS = f"{{{MAIN_NS}}}"


def sparse_changes(frame, previous):
    if not (frame.index.equals(previous.index) and frame.columns.equals(previous.columns)
            and frame.dtypes.equals(previous.dtypes)):
        return None
    changes = {}
    for index in range(frame.shape[1]):
        current, original = frame.iloc[:, index], previous.iloc[:, index]
        equal = current.eq(original).fillna(False) | (current.isna() & original.isna())
        rows = (~equal).to_numpy(dtype=bool).nonzero()[0]
        if len(rows) + len(changes) > MAX_CELL_UPDATES:
            return None
        column = get_column_letter(index + 1)
        for offset in rows:
            before, after = original.iat[offset], current.iat[offset]
            if isinstance(before, str) and isinstance(after, str) and after.strip():
                value = after[:32767]
                if ILLEGAL_CHARACTERS_RE.search(value):
                    return None
                changes[f"{column}{offset + 2}"] = ("inlineStr", value)
            elif is_bool_dtype(current) and not current.isna().iat[offset] and not original.isna().iat[offset]:
                changes[f"{column}{offset + 2}"] = ("b", "1" if after else "0")
            elif (isinstance(before, Real) and isinstance(after, Real)
                  and not isinstance(before, bool) and not isinstance(after, bool)
                  and isfinite(before) and isfinite(after)):
                changes[f"{column}{offset + 2}"] = ("n", safe_string(after))
            else:
                return None
    return changes


def sparse_sheet_content(base, name, changes):
    if etree is None or not changes:
        return None
    with BytesIO(base) as content:
        book = load_workbook(content, read_only=True, data_only=True, keep_links=False)
        try:
            # The existing calculation setting lets Excel recalculate dependent formulas on open.
            if book.calculation is None or not book.calculation.fullCalcOnLoad:
                return None
            part = book[name]._worksheet_path
        finally:
            book.close()
    with ZipFile(BytesIO(base)) as source:
        if "xl/calcChain.xml" in source.namelist():
            return None
        parser = etree.XMLParser(resolve_entities=False, no_network=True, strip_cdata=False)
        sheet = etree.fromstring(source.read(part), parser)
        if sheet.tag != SHEET_NS + "worksheet":
            return None
        pending = changes.copy()
        for cell in sheet.iter(SHEET_NS + "c"):
            change = pending.pop(cell.get("r"), None)
            if change is None:
                continue
            kind, value = change
            if cell.get("t", "n") != kind or cell.find(SHEET_NS + "f") is not None:
                return None
            atom = cell.find(SHEET_NS + ("is/" + SHEET_NS + "t" if kind == "inlineStr" else "v"))
            if atom is None or atom.text is None or (kind == "inlineStr" and cell.find(SHEET_NS + "is/" + SHEET_NS + "r") is not None):
                return None
            atom.text = value
            if kind == "inlineStr":
                if value != value.strip():
                    atom.set(XML_SPACE, "preserve")
                else:
                    atom.attrib.pop(XML_SPACE, None)
            if not pending:
                return rewrite_parts(source, {part: etree.tostring(sheet, encoding="UTF-8")})
        return None


def save_changed_cells(root, name, sheet, stamp, frame, formats, base, previous):
    changes = sparse_changes(frame, previous) if etree is not None else None
    content = sparse_sheet_content(base, sheet, changes)
    if content is None:
        return write_sheet_snapshot(root, name, sheet, stamp, frame, formats, base, word_rules={})
    saved = save_workbook(name, content, expected_stamp=stamp, root=root)
    return saved, saved_workbook_stamp(saved, root=root), sha256(content).digest()
