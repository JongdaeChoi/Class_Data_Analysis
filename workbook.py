from io import BytesIO
from zipfile import ZipFile

import pandas as pd
from pandas.api.types import is_bool_dtype, is_datetime64_any_dtype, is_numeric_dtype
from pandas.io.excel._openpyxl import OpenpyxlReader

MAX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024
REPLACE_VALUE = "값 치환"
FILL_MISSING = "결측값 채우기"
DATE_DISPLAY = "날짜표시"
DEDUPLICATE = "중복행 제거"
DATE_TEXT_FORMATS = {"yyyy-mm-dd": "%Y-%m-%d", "mm-dd": "%m-%d", "dd": "%d"}
EXCEL_DATE_FORMATS = set(DATE_TEXT_FORMATS)


def open_excel(content, *, saved=False):
    with ZipFile(BytesIO(content)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("압축을 푼 파일이 150MB를 넘습니다. 파일을 나누어 올려 주세요.")
    excel_file = SavedExcelFile if saved else pd.ExcelFile
    return excel_file(BytesIO(content), engine="openpyxl")


def read_sheet(content, sheet):
    frame = pd.read_excel(
        BytesIO(content) if isinstance(content, bytes) else content, sheet_name=sheet, engine="openpyxl",
        keep_default_na=False, na_values=[""], dtype=object,
    ).infer_objects()
    frame.columns = frame.columns.map(str)
    # Excel can contain both a textual and a numeric version of the same header.
    used = set()
    original = set(frame.columns)
    columns = []
    for header in frame.columns:
        column = header
        if header in used:
            suffix = 2
            column = f"{header} ({suffix})"
            while column in used or column in original:
                suffix += 1
                column = f"{header} ({suffix})"
        columns.append(column)
        used.add(column)
    frame.columns = columns
    for name, series in frame.items():
        if series.dtype == object:
            values = series.dropna()
            if len(values) and values.map(lambda value: type(value) is bool).all():
                frame[name] = series.astype("boolean")
    return frame


class SavedSheetRows:
    """Collect view metadata while pandas consumes the same cell rows."""

    def __init__(self, sheet):
        self.sheet = sheet
        self.original_max_row = sheet.max_row
        self.original_max_column = sheet.max_column
        self.row_count = 0
        self.date_styles = {}

    def reset_dimensions(self):
        self.sheet.reset_dimensions()

    @property
    def rows(self):
        pending = set()
        width = 0
        for number, row in enumerate(self.sheet.rows, start=1):
            if number > 1 and (self.original_max_row is None or number <= self.original_max_row):
                self.row_count = number - 1
                limit = len(row) if self.original_max_column is None else min(len(row), self.original_max_column)
                if limit > width:
                    pending.update(range(width, limit))
                    width = limit
                for index in tuple(pending):
                    if index < limit and row[index].value is not None:
                        pending.remove(index)
                        style = row[index].number_format.lower()
                        if style in EXCEL_DATE_FORMATS:
                            self.date_styles[index] = style
            yield row


class SavedOpenpyxlReader(OpenpyxlReader):
    def get_sheet_data(self, sheet, file_rows_needed=None):
        self.sheet_view = SavedSheetRows(sheet)
        # Preserve pandas' cell conversions, missing values, and header rules.
        return super().get_sheet_data(self.sheet_view, file_rows_needed)


class SavedExcelFile(pd.ExcelFile):
    # Limit the pandas engine override to this reader. Uploaded files use the default.
    _engines = {**pd.ExcelFile._engines, "openpyxl": SavedOpenpyxlReader}

    def read_with_view(self, sheet):
        frame = read_sheet(self, sheet)
        view = self._reader.sheet_view
        date_formats = {
            name: view.date_styles[index]
            for index, (name, series) in enumerate(frame.items())
            if index in view.date_styles and series.dtype.kind == "M"
        }
        if view.row_count > len(frame):
            frame = frame.reindex(range(view.row_count))
        return frame, date_formats


def column_kind(series):
    if is_bool_dtype(series):
        return "논리값"
    if is_numeric_dtype(series):
        return "숫자"
    if is_datetime64_any_dtype(series):
        return "날짜"
    return "텍스트/범주"


def profile(frame):
    columns = pd.DataFrame([
        {
            "열": name,
            "유형": column_kind(series),
            "결측값": int(series.isna().sum()),
            "결측률 (%)": round(series.isna().mean() * 100, 2) if len(frame) else 0,
            "고유값": int(series.nunique()),
        }
        for name, series in frame.items()
    ])
    numeric = [name for name, series in frame.items() if column_kind(series) == "숫자"]
    statistics = frame[numeric].describe().T if numeric else pd.DataFrame()
    return columns, statistics


def replacement_value(series, text):
    if text is None or text == "":
        raise ValueError("기본값과 바꿀값을 모두 입력해 주세요.")

    kind = column_kind(series)
    if kind == "논리값":
        if text.lower() in ("true", "false"):
            return text.lower() == "true"
    elif kind in ("숫자", "날짜"):
        try:
            candidate = pd.Series([text], dtype=series.dtype).iloc[0]
            if pd.notna(candidate) and candidate not in (float("inf"), -float("inf")):
                return candidate
        except (TypeError, ValueError, OverflowError):
            pass
    else:
        return text
    raise ValueError(f"'{text}' 값을 이 열의 유형({kind})으로 해석할 수 없습니다.")


def replacement_matches(series, original):
    value = replacement_value(series, original)
    source = series.astype("string") if column_kind(series) == "텍스트/범주" else series
    return source.eq(value).fillna(False)


def numeric_values(series):
    return pd.to_numeric(series, errors="coerce").replace([float("inf"), -float("inf")], float("nan"))


def date_values(series):
    if column_kind(series) == "숫자":
        serials = series.where(series.between(-100_000, 130_000))
        return pd.to_datetime(serials, unit="D", origin="1899-12-30", errors="coerce")
    text = series.astype("string").str.strip()
    has_full_date = text.str.fullmatch(r"\d{4}([./-])\d{1,2}\1\d{1,2}(?:[ T]\d{2}:\d{2}.*)?", na=False)
    return pd.to_datetime(text.where(has_full_date), format="mixed", errors="coerce", utc=True).dt.tz_convert(None)


def preprocessing_options(series):
    row_actions = ("결측행 제거", DEDUPLICATE)
    if not series.notna().any():
        return (FILL_MISSING, *row_actions) if len(series) else row_actions
    kind = column_kind(series)
    options = [REPLACE_VALUE]
    if kind == "날짜":
        options.append(DATE_DISPLAY)
    if series.isna().any():
        options.append(FILL_MISSING)
    if kind in ("날짜", "논리값") or (kind == "텍스트/범주" and numeric_values(series).notna().any()):
        options.append("숫자로 변환")
    if kind in ("숫자", "텍스트/범주") and date_values(series).notna().any():
        options.append("날짜로 변환")
    if kind != "텍스트/범주":
        options.append("텍스트로 변환")
    if kind == "숫자":
        options.append("중앙값으로 채우기")
    return (*options, "최빈값으로 채우기", *row_actions)


def preprocess(frame, action, column=None, original=None, replacement=None):
    if action in (DEDUPLICATE, "중복 행 제거"):
        return frame.drop_duplicates().reset_index(drop=True), DEDUPLICATE

    series = frame[column]
    label = f"{action} · {column}"
    if action == FILL_MISSING:
        if not replacement or not replacement.strip():
            raise ValueError("채울 값을 입력해 주세요.")
        if not series.isna().any():
            raise ValueError("채울 결측값이 없습니다.")
        if not series.notna().any():
            result = series.astype("string").fillna(replacement)
        else:
            result = series.fillna(replacement_value(series, replacement))
        return frame.assign(**{column: result}), label
    if action in (REPLACE_VALUE, "기본값 → 바꿀값"):
        matches = replacement_matches(series, original)
        new_value = replacement_value(series, replacement)
        if not matches.any():
            raise ValueError("기본값과 일치하는 행이 없습니다.")
        if new_value == replacement_value(series, original):
            raise ValueError("기본값과 다른 값을 입력해 주세요.")
        label = f"값 치환 · {column} · {original} → {replacement} · {matches.sum():,}개 변경"
        return frame.assign(**{column: series.mask(matches, new_value)}), label
    if action == "결측행 제거":
        return frame.dropna(subset=[column]).reset_index(drop=True), label

    if action == "숫자로 변환":
        if column_kind(series) == "날짜":
            result = (series - pd.Timestamp("1899-12-30")) / pd.Timedelta(days=1)
        else:
            result = numeric_values(series)
            if is_bool_dtype(result):
                result = result.astype("Int64")
    elif action == "날짜로 변환":
        result = date_values(series)
    elif action == "텍스트로 변환":
        result = series.astype("string")
    elif action == DATE_DISPLAY:
        if column_kind(series) != "날짜" or replacement not in DATE_TEXT_FORMATS:
            raise ValueError("날짜 열과 날짜 형식을 선택해 주세요.")
        result = series.dt.strftime(DATE_TEXT_FORMATS[replacement]).astype("string")
    elif action == "중앙값으로 채우기":
        if column_kind(series) != "숫자" or series.dropna().empty:
            raise ValueError("비어 있지 않은 숫자 값이 있는 열을 선택해 주세요.")
        median = series.median()
        if pd.api.types.is_integer_dtype(series) and not float(median).is_integer():
            series = series.astype("Float64")
        result = series.fillna(median)
    elif action == "최빈값으로 채우기":
        counts = series.value_counts(sort=False, dropna=True)
        if counts.empty:
            raise ValueError("이 열에 채우는 데 사용할 값이 없습니다.")
        result = series.fillna(counts.idxmax())
    else:
        raise ValueError("알 수 없는 전처리 작업입니다.")

    added_missing = int((result.isna() & series.notna()).sum())
    if added_missing:
        label += f" · 변환 실패 {added_missing:,}개를 결측값으로 처리"
    updated = frame.copy()
    updated[column] = result
    return updated, label
