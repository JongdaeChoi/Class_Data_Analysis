import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from insight_history import database

ROOT = Path(__file__).resolve().parent / "saved_workbooks"
WINDOWS_DEVICE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def list_workbooks():
    return sorted(
        (path for path in ROOT.glob("*.xlsx") if path.is_file() and not path.is_symlink()),
        key=lambda path: path.name.casefold(),
    )


def saved_workbook_path(name, *, root=None):
    if Path(name).name != name or not name.lower().endswith(".xlsx"):
        raise ValueError("저장 파일 이름을 확인해 주세요.")
    path = (ROOT if root is None else root) / name
    if path.is_symlink():
        raise ValueError("저장 목록의 엑셀 파일을 선택해 주세요.")
    return path


def open_workbook(name):
    return saved_workbook_path(name).read_bytes()


def saved_workbook_stamp(name, *, root=None):
    stat = saved_workbook_path(name, root=root).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def get_default_workbook():
    with database() as connection:
        row = connection.execute("SELECT value FROM settings WHERE name = 'default_workbook'").fetchone()
    return row["value"] if row else None


def set_default_workbook(name):
    if name is not None:
        if not saved_workbook_path(name).is_file():
            raise ValueError("선택한 저장본을 찾을 수 없습니다.")
    with database() as connection:
        if name is None:
            connection.execute("DELETE FROM settings WHERE name = 'default_workbook'")
        else:
            connection.execute(
                "INSERT OR REPLACE INTO settings (name, value) VALUES ('default_workbook', ?)", (name,),
            )


def delete_workbook(name, expected_stamp):
    if saved_workbook_stamp(name) != expected_stamp:
        raise ValueError("저장본이 변경되었습니다. 목록을 다시 확인해 주세요.")
    with database() as connection:
        connection.execute("DELETE FROM settings WHERE name = 'default_workbook' AND value = ?", (name,))
        saved_workbook_path(name).unlink()


def save_workbook(name, content, *, expected_stamp=None, root=None):
    stem = name.strip()
    if stem.lower().endswith(".xlsx"):
        stem = stem[:-5].rstrip()
    if not stem or (expected_stamp is None and len(stem) > 120) or stem.endswith(".") or WINDOWS_DEVICE.match(stem) or any(
        char in '<>:"/\\|?*' or ord(char) < 32 for char in stem
    ):
        raise ValueError("저장 파일명을 확인해 주세요. 특수문자 없이 120자 이내로 입력할 수 있습니다.")

    root = ROOT if root is None else root
    root.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=root, prefix=".saving-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
        filename = f"{stem}.xlsx"
        destination = saved_workbook_path(filename, root=root)
        try:
            if expected_stamp is not None:
                if saved_workbook_stamp(filename, root=root) != expected_stamp:
                    raise ValueError("저장본이 변경되었습니다. 다시 열어 주세요.")
                temporary.replace(destination)
            elif os.name == "nt":
                temporary.rename(destination)
            else:
                os.link(temporary, destination)
        except FileExistsError as error:
            raise ValueError("저장본이 변경되었습니다. 다시 열어 주세요.") from error
        return filename
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


