"""Update an existing saved XLSX without rebuilding its unchanged worksheets."""
from hashlib import sha256
from io import BytesIO
from xml.dom import minidom
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook, load_workbook

from analysis_history_xlsx import analysis_metadata_sheet, append_analysis
from saved_workbooks import save_workbook, saved_workbook_stamp

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOCUMENT_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
WORKBOOK_PART = "xl/workbook.xml"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
CONTENT_TYPES = "[Content_Types].xml"


def rewrite_parts(source, changes):
    output = BytesIO()
    with ZipFile(output, "w") as updated:
        updated.comment = source.comment
        for entry in source.infolist():
            data = changes.pop(entry.filename) if entry.filename in changes else source.read(entry)
            updated.writestr(entry, data)
        for name, data in changes.items():
            updated.writestr(name, data, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def append_sheet_parts(source, title, payload):
    # Preserve namespace declarations and prefixes referenced by extension attributes.
    with (
        minidom.parseString(source.read(WORKBOOK_PART)) as workbook,
        minidom.parseString(source.read(WORKBOOK_RELS)) as relationships,
        minidom.parseString(source.read(CONTENT_TYPES)) as types,
    ):
        sheets = workbook.getElementsByTagNameNS(MAIN_NS, "sheets")[0]
        entries = sheets.getElementsByTagNameNS(MAIN_NS, "sheet")
        sheet_id = max(int(entry.getAttribute("sheetId")) for entry in entries) + 1
        rel_root = relationships.documentElement
        type_root = types.documentElement
        used_ids = {item.getAttribute("Id") for item in rel_root.getElementsByTagNameNS(PACKAGE_REL_NS, "Relationship")}
        used_parts = set(source.namelist())
        used_parts.update(item.getAttribute("PartName").lstrip("/")
                          for item in type_root.getElementsByTagNameNS(CONTENT_TYPES_NS, "Override"))
        rel_number = 1
        while f"rId{rel_number}" in used_ids:
            rel_number += 1
        number = sheet_id
        while f"xl/worksheets/sheet{number}.xml" in used_parts:
            number += 1
        rel_id = f"rId{rel_number}"
        part = f"xl/worksheets/sheet{number}.xml"
        workbook_element = workbook.createElementNS(MAIN_NS, sheets.prefix + ":sheet" if sheets.prefix else "sheet")
        workbook_element.setAttribute("name", title)
        workbook_element.setAttribute("sheetId", str(sheet_id))
        workbook_element.setAttribute("state", "hidden")
        workbook_element.setAttribute("xmlns:r", DOCUMENT_REL_NS)
        workbook_element.setAttributeNS(DOCUMENT_REL_NS, "r:id", rel_id)
        sheets.appendChild(workbook_element)

        relation = relationships.createElementNS(PACKAGE_REL_NS,
                                                  rel_root.prefix + ":Relationship" if rel_root.prefix else "Relationship")
        relation.setAttribute("Id", rel_id)
        relation.setAttribute("Type", DOCUMENT_REL_NS + "/worksheet")
        relation.setAttribute("Target", part.removeprefix("xl/"))
        rel_root.appendChild(relation)

        overrides = types.createElementNS(CONTENT_TYPES_NS,
                                          type_root.prefix + ":Override" if type_root.prefix else "Override")
        overrides.setAttribute("PartName", "/" + part)
        overrides.setAttribute("ContentType", "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
        type_root.appendChild(overrides)
        return {
            WORKBOOK_PART: workbook.toxml(encoding="utf-8"),
            WORKBOOK_RELS: relationships.toxml(encoding="utf-8"),
            CONTENT_TYPES: types.toxml(encoding="utf-8"),
            part: payload,
        }


def analysis_only_content(base, source_sheet, analysis):
    entries = Workbook()
    entries.remove(entries.active)
    with BytesIO(base) as content:
        book = load_workbook(content, read_only=True, data_only=True, keep_links=False)
        try:
            existing = analysis_metadata_sheet(book)
            for name in book.sheetnames:
                copy = entries.create_sheet(name)
                if existing is not None and name == existing.title:
                    copy.sheet_state = existing.sheet_state
                    for row in existing.iter_rows(max_col=4, values_only=True):
                        copy.append(row)
                        for cell in copy[copy.max_row]:
                            if isinstance(cell.value, str):
                                cell.data_type = "s"
            existing_part = existing._worksheet_path if existing is not None else None
        finally:
            book.close()
    append_analysis(entries, source_sheet, *analysis)
    metadata = analysis_metadata_sheet(entries)
    output = BytesIO()
    entries.save(output)
    part = f"xl/worksheets/sheet{entries.index(metadata) + 1}.xml"
    with ZipFile(output) as generated, ZipFile(BytesIO(base)) as source:
        payload = generated.read(part)
        changes = ({existing_part: payload} if existing_part is not None
                   else append_sheet_parts(source, metadata.title, payload))
        return rewrite_parts(source, changes)


def save_analysis_only(root, name, sheet, stamp, base, analysis):
    content = analysis_only_content(base, sheet, analysis)
    saved = save_workbook(name, content, expected_stamp=stamp, root=root)
    return saved, saved_workbook_stamp(saved, root=root), sha256(content).digest()
