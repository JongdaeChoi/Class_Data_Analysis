import hashlib
import math
import re
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack
from multiprocessing import get_context
from pathlib import Path
from dataclasses import replace
from zipfile import BadZipFile

import pandas as pd
import streamlit as st
from openpyxl.utils.exceptions import InvalidFileException

from analysis import AGGREGATIONS, COUNT, AnalysisResult, smallest_mode, summarize_columns, summarize_groups
from analysis_chart_display import show_editor
from word_cloud_display import show_wordcloud
from analysis_history_xlsx import analysis_metadata_sheet, read_analysis_history
from analysis_requests import ColumnSummarySpec, SummarySpec, summary_spec, workspace_action
from chart_editor import CHOICE_BY_LABEL, RawSummary, available_charts, grouped_model, raw_scatter_model
from matrix_chart import matrix_cells, matrix_chart_choices, matrix_chart_model, matrix_chart_slices
import saved_workbooks
from insights import analysis_period, count_unit, report_evidence, table_records
from insights_view import insights_panel
from saved_workbooks import (delete_workbook, get_default_workbook, list_workbooks, open_workbook,
                             saved_workbook_stamp, set_default_workbook)
from workbook_cell_updates import save_changed_cells
from workbook_updates import save_analysis_only
from worksheet_snapshot import write_sheet_snapshot
from upload_snapshot import write_first_upload_snapshot
from workbook import (DATE_DISPLAY, FILL_MISSING, REPLACE_VALUE, column_kind, open_excel, preprocess, preprocessing_options,
                      profile, read_sheet)
from workspace_layout import summary_chart_columns, workspace_columns
from sheet_preview_pager import show_preview_pager
from summary_clipboard import show_copy_table
from summary_column_checks import show_summary_column_checks
from summary_mode_picker import show_summary_select
from matrix_summary import MatrixSpec, matrix_summary, show_matrix
from word_frequency import WORD_FREQUENCY, apply_word_edits, count_words, word_groups, word_table
from word_frequency_xlsx import read_word_rules, word_metadata_sheet

MAX_UPLOAD_BYTES = 40 * 1024 * 1024
EXCEL_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATE_FORMATS = {"yyyy-mm-dd": "YYYY-MM-DD", "mm-dd": "MM-DD", "dd": "DD"}
COLUMN_TYPE_CONVERSIONS = {"숫자": "숫자로 변환", "날짜": "날짜로 변환", "텍스트": "텍스트로 변환"}
SUMMARY_MODES = (
    ("원본", "원본", False),
    ("열별", "항목별", False),
    ("그룹별", "그룹별", False),
    ("크로스탭", "크로스탭", False),
    ("상관계수", "상관계수", False),
    (WORD_FREQUENCY, WORD_FREQUENCY, False),
)
ACTIVE_SUMMARY_MODES = {value for value, _, disabled in SUMMARY_MODES if not disabled}
CORRELATION_KINDS = (
    ("열 간 상관", "열 간 상관", False),
    ("고유값 간 연관", "고유값 간 연관", True),
)
ACTIVE_CORRELATION_KINDS = {value for value, _, disabled in CORRELATION_KINDS if not disabled}
ANALYSIS_MODES = {"raw": "원본", "columns": "열별", "group": "그룹별", "cross": "크로스탭",
                  "corr": "상관계수", "words": WORD_FREQUENCY}
CHART_TYPES = {label: choice.kind for label, choice in CHOICE_BY_LABEL.items()}
CHART_TYPES.update({"그룹막대": "grouped", "누적막대": "stack"})
WORD_CLOUD = "워드 클라우드"
WORD_LIMIT_CHARTS = ("막대", "트리맵", "파이")
WORD_CHARTS = {WORD_CLOUD: "wordcloud", **{label: CHART_TYPES[label] for label in (*WORD_LIMIT_CHARTS, "히스토그램")}}
DEFAULT_WORD_LIMIT = 20


def show_table(frame, date_formats=None, *, width="stretch", column_width=None, black_text=False, **kwargs):
    display = frame.copy()
    for name in display.select_dtypes(include="object").columns:
        display[name] = display[name].astype("string")
    column_config = {
        name: st.column_config.Column(width=column_width)
        for name in display.columns
    } if column_width is not None else {}
    column_config.update({
        name: st.column_config.DatetimeColumn(format=DATE_FORMATS[style], width=column_width)
        for name, style in (date_formats or {}).items()
        if name in display.columns and column_kind(display[name]) == "날짜"
    })
    if black_text and display.size <= pd.get_option("styler.render.max_elements"):
        def format_number(value):
            if not math.isfinite(value):
                return str(value)
            if not value:
                return "0"
            decimals = max(4, -int(f"{value:e}".split("e")[1]))
            return f"{value:.{decimals}f}".rstrip("0").rstrip(".")

        formats = dict.fromkeys(display.select_dtypes(include="floating").columns, format_number)
        display = display.style.set_properties(color="#000000").format(formats, na_rep="")
    st.dataframe(display, width=width, column_config=column_config, **kwargs)


def load_source(name, fingerprint, read_content, *, saved=False):
    state = st.session_state
    token = (saved, name, fingerprint)
    with ExitStack() as stack:
        content = workbook = None
        if state.get("workbook_token") != token:
            content = read_content()
            if not saved and len(content) > MAX_UPLOAD_BYTES:
                raise ValueError("40MB 이하의 .xlsx 파일을 선택해 주세요.")
            workbook_id = (name, hashlib.sha256(content).hexdigest())
            if state.get("workbook_id") != workbook_id:
                workbook = stack.enter_context(open_excel(content, saved=saved))
                metadata = word_metadata_sheet(workbook.book)
                analysis_metadata = analysis_metadata_sheet(workbook.book)
                metadata_names = {item.title for item in (metadata, analysis_metadata) if item is not None}
                names = [name for name in workbook.sheet_names if name not in metadata_names]
                if not names:
                    raise ValueError("선택할 시트가 없습니다.")
                state.pop("saved_sheet_checkpoint", None)
                state.workbook_id = workbook_id
                state.sheet_names = names
                state.analysis_history = read_analysis_history(workbook.book)
                state.saved_analysis_picker = None
                state.pop("active_saved_analysis", None)
                state.workbook_version = state.get("workbook_version", 0) + 1
                state.pop("source_id", None)
            state.workbook_token = token
        sheet = st.selectbox("시트", state.sheet_names, key=f"sheet_{state.workbook_version}",
                             label_visibility="collapsed")
        source_id = (state.workbook_version, sheet)
        if state.get("source_id") == source_id:
            return
        if workbook is None:
            if content is None:
                content = read_content()
            workbook = stack.enter_context(open_excel(content, saved=saved))
        if not saved and (snapshot := state.get("uploaded_save_snapshot")) and snapshot[0] == token:
            _, snapshot_name, snapshot_stamp = snapshot
            try:
                if saved_workbook_stamp(snapshot_name) == snapshot_stamp:
                    workbook = stack.enter_context(open_excel(open_workbook(snapshot_name), saved=True))
            except (OSError, ValueError, BadZipFile, InvalidFileException):
                state.pop("uploaded_save_snapshot", None)
        if hasattr(workbook, "read_with_view"):
            raw, date_formats = workbook.read_with_view(sheet)
        else:
            raw, date_formats = read_sheet(workbook, sheet), {}
        state.pop("guided_summary", None)
        state.pop("summary_column_renames", None)
        state.source_id = source_id
        state.raw = raw
        state.working = raw
        state.analysis_columns = analysis_columns_for_sheet()
        state.raw_date_formats = date_formats
        state.date_formats = date_formats
        state.eda = False
        scope = word_scope()
        if state.pop("reopen_word_settings", False):
            # Opening a file again restores the saved rules; changing sheets keeps session edits.
            for key in ("word_rules_by_sheet", "word_drafts_by_sheet"):
                cache = state.get(key, {})
                for cached_scope in tuple(cache):
                    if cached_scope[:-1] == scope[:-1]:
                        del cache[cached_scope]
        state.sheet_word_rules = read_word_rules(word_metadata_sheet(workbook.book), sheet)
        restored = {column: rules for column, rules in state.sheet_word_rules.items() if column in raw}
        rules_by_sheet = state.setdefault("word_rules_by_sheet", {})
        if restored and scope not in rules_by_sheet:
            rules_by_sheet[scope] = {column: (rules, 1) for column, rules in restored.items()}
        if rules_by_sheet.get(scope):
            state.eda = True
            state.eda_result_tab = WORD_FREQUENCY
        state.revision = state.get("revision", 0) + 1
        state.source_version = state.get("source_version", 0) + 1
        if saved and not state.get("detached_saved_content"):
            remember_saved_sheet(name, fingerprint, content, restored)


def select_workbook(name=None):
    state = st.session_state
    state.saved_source = name
    state.pop("pending_analysis_restore", None)
    state.pop("active_saved_analysis", None)
    state.saved_analysis_picker = None
    state.pop("uploaded_save_snapshot", None)
    state.reopen_word_settings = True
    state.upload_version = state.get("upload_version", 0) + 1
    state.pop("source_id", None)
    state.pop("detached_saved_content", None)
    state.pop("saved_delete_request", None)


def choose_saved_analysis():
    state = st.session_state
    entry = state.get("saved_analysis_picker")
    state.pop("active_saved_analysis", None)
    properties = state.get("analysis_history", {}).get(entry)
    if properties is not None:
        state.pending_analysis_restore = state.workbook_version, entry, properties
        state[f"sheet_{state.workbook_version}"] = entry[0]
        state.workflow_stage = "데이터 분석"


def workbook_toolbar(load_tab):
    state = st.session_state
    finish_sheet_save()
    if not state.get("default_workbook_checked"):
        state.default_workbook_checked = True
        try:
            default = get_default_workbook()
            if default is not None:
                saved_workbook_stamp(default)
                if state.get("saved_source") is None and not state.get("source_id"):
                    select_workbook(default)
                    state.default_workbook_loading = True
        except (OSError, ValueError):
            state.saved_notice = "기본 파일을 찾을 수 없습니다. 저장 목록에서 다시 지정해 주세요."
        except sqlite3.Error:
            state.saved_notice = "기본 파일 설정을 읽을 수 없습니다. 파일을 직접 선택해 주세요."
    cells = st.columns(9, gap=None, vertical_alignment="center")
    file_label, file_cell, close_cell, upload_cell, save_cell, list_cell, analysis_cell, sheet_label, sheet_cell = cells
    file_label.html('<span class="workbook-field-label" aria-hidden="true">파일</span>')
    sheet_label.html('<span class="workbook-field-label" aria-hidden="true">시트</span>')
    upload_cell.html('<button type="button" class="workbook-upload-button">업로드</button>')
    with st.container(key="excel-uploader"):
        upload_version = state.get("upload_version", 0)
        upload = st.file_uploader(
            "엑셀 파일 선택", type=["xlsx"], label_visibility="collapsed",
            key=f"excel_upload_{upload_version}" if upload_version else None,
        )

    if upload is not None and state.pop("saved_source", None) is not None:
        state.pop("source_id", None)
        state.pop("detached_saved_content", None)
    if list_cell.button("저장 목록", width="stretch"):
        state.pop("saved_delete_request", None)
        saved_workbook_manager()
    loading = None
    if state.get("default_workbook_loading") and upload is None:
        loading = load_tab.empty()
        loading.info("기본 파일 불러오는 중…")
    with sheet_cell:
        has_source = load_toolbar_sheet(upload)
    if loading is not None:
        loading.empty()
    if state.pop("default_workbook_loading", False) and not has_source:
        state.saved_source = None
    history = state.get("analysis_history", {}) if has_source else {}
    selected = state.get("saved_analysis_picker")
    if selected is not None and (selected not in history or state.source_id[1] != selected[0]):
        state.saved_analysis_picker = None
        state.pop("active_saved_analysis", None)
    # Duplicate titles across sheets retain distinct selectable values without adding sheet headers.
    captions = {}
    used = set()
    for entry in history:
        caption = entry[1]
        while caption in used:
            caption += "\u200b"
        captions[entry] = caption
        used.add(caption)
    analysis_cell.selectbox(
        "저장한 분석 선택", list(history), index=None, placeholder="저장한 분석 선택",
        format_func=captions.__getitem__, key="saved_analysis_picker", label_visibility="collapsed",
        disabled=not history or bool(state.get("sheet_save_job")), on_change=choose_saved_analysis,
    )
    name = state.workbook_id[0] if has_source else ""
    file_cell.text_input("파일", value=name, placeholder="열린 파일 없음", disabled=True, label_visibility="collapsed")
    close_cell.button("×", help="현재 파일 닫기", on_click=select_workbook, width="stretch",
                      disabled=upload is None and state.get("saved_source") is None)
    saving = bool(state.get("sheet_save_job"))
    source = (state.workbook_token, state.source_id) if has_source else None
    save_cell.button("저장 중…" if saving else "저장", key="save_current_workbook",
                     disabled=not has_source or saving, width="stretch", on_click=request_sheet_save,
                     args=(state.sheet_save_intent, source))
    if saving:
        poll_sheet_save()
    if notice := state.pop("saved_notice", None):
        st.toast(notice)
    return has_source, upload


def load_toolbar_sheet(upload):
    state = st.session_state
    saved = state.get("saved_source")
    if upload is None and saved is None:
        state.pop("source_id", None)
        st.selectbox("시트", [], placeholder="파일을 먼저 선택하세요", disabled=True, label_visibility="collapsed")
        return False
    try:
        if saved is not None:
            if detached := state.get("detached_saved_content"):
                stamp, content = detached
                load_source(saved, stamp, lambda: content, saved=True)
            else:
                job = state.get("sheet_save_job")
                token = state.get("workbook_token")
                if job and token == job["source"][0] and token[:2] == (True, saved):
                    # The worker may replace the file before its result can be consumed.
                    stamp = token[2]
                else:
                    stamp = saved_workbook_stamp(saved)
                load_source(saved, stamp, lambda: open_workbook(saved), saved=True)
        else:
            load_source(upload.name, upload.file_id, upload.getvalue)
    except (BadZipFile, InvalidFileException, ValueError, OSError, KeyError, SyntaxError) as error:
        st.error(f"엑셀 파일을 열 수 없습니다. {error}")
        state.pop("source_id", None)
        return False
    if state.raw.empty and (saved is None or not len(state.raw.columns)):
        st.warning("선택한 시트에 분석할 행이 없습니다. 다른 시트를 선택해 주세요.")
        state.pop("source_id", None)
        return False
    return True


def remember_saved_sheet(name, stamp, content, word_rules):
    state = st.session_state
    state.saved_sheet_checkpoint = {
        "target": (state.source_id, name, stamp),
        "digest": hashlib.sha256(content).digest(),
        "frame": state.working,
        "date_formats": state.date_formats.copy(),
        "word_rules": word_rules,
    }


@st.cache_resource
def analysis_save_executor():
    return ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))


def request_sheet_save(intent, source):
    # The callback can record the click without a Streamlit yield point during tab changes.
    intent.clear()
    intent["source"] = source


def save_current_sheet(upload):
    state = st.session_state
    intent = state.sheet_save_intent
    token, source_id = intent["source"]
    analysis = intent.pop("analysis", None)
    saved_source = state.get("saved_source")
    name = saved_source or f"{Path(state.workbook_id[0]).stem[:116]}_전처리.xlsx"
    frame, formats = state.working, state.date_formats.copy()
    word_rules = saved_word_rules()
    detached = state.get("detached_saved_content")
    analysis_only = False
    previous_frame = None
    try:
        try:
            stamp = saved_workbook_stamp(name)
        except FileNotFoundError:
            stamp = None
        if saved_source and not detached and token != (True, name, stamp):
            raise ValueError("저장본이 변경되었습니다. 다시 열어 주세요.")
        if stamp is not None:
            base = open_workbook(name)
            checkpoint = state.get("saved_sheet_checkpoint")
            if not detached and checkpoint and checkpoint["target"] == (source_id, name, stamp):
                if hashlib.sha256(base).digest() != checkpoint["digest"]:
                    if saved_source:
                        raise ValueError("저장본이 변경되었습니다. 다시 열어 주세요.")
                elif formats == checkpoint["date_formats"] and word_rules == checkpoint.get("word_rules", {}):
                    saved_frame = checkpoint["frame"]
                    if frame is saved_frame or frame.equals(saved_frame):
                        if analysis is None:
                            if saved_workbook_stamp(name) != stamp:
                                raise ValueError("저장본이 변경되었습니다. 다시 열어 주세요.")
                            state.saved_notice = "변경 사항이 없어 저장본을 그대로 사용합니다."
                            intent.pop("source", None)
                            return
                        analysis_only = True
                    elif analysis is None and not word_rules:
                        previous_frame = saved_frame
        else:
            base = detached[1] if detached else upload.getvalue()
    except ValueError as error:
        intent.pop("source", None)
        st.error(str(error))
        return
    except OSError:
        intent.pop("source", None)
        st.error("엑셀 파일을 저장할 수 없습니다. 저장 폴더를 확인해 주세요.")
        return

    first_untouched_upload = (
        stamp is None and saved_source is None and upload is not None and not detached
        and analysis is None and frame is state.raw and formats == state.raw_date_formats
        and not word_rules and not state.get("sheet_word_rules")
    )
    executor = analysis_save_executor()
    job = {
        "source": (token, source_id),
        "source_version": state.source_version,
        "name": name,
        "frame": frame,
        "date_formats": formats,
        "word_rules": word_rules,
        "analysis": analysis,
    }
    # Publish the job before starting the worker so a tab rerun can always find it.
    state.sheet_save_job = job
    try:
        if analysis_only:
            job["future"] = executor.submit(
                save_analysis_only, saved_workbooks.ROOT, name, source_id[1], stamp, base, analysis,
            )
        elif previous_frame is not None:
            job["future"] = executor.submit(
                save_changed_cells, saved_workbooks.ROOT, name, source_id[1], stamp, frame, formats, base, previous_frame,
            )
        elif first_untouched_upload:
            job["future"] = executor.submit(
                write_first_upload_snapshot, saved_workbooks.ROOT, name, source_id[1], frame, formats, base,
            )
        else:
            job["future"] = executor.submit(
                write_sheet_snapshot, saved_workbooks.ROOT, name, source_id[1], stamp, frame, formats, base,
                word_rules=word_rules, analysis=analysis,
            )
    except RuntimeError:
        analysis_save_executor.clear()
        state.pop("sheet_save_job", None)
        intent.pop("source", None)
        st.error("엑셀 파일 저장을 시작할 수 없습니다. 다시 시도해 주세요.")
        return
    intent.pop("source", None)
    st.rerun()


def finish_sheet_save():
    state = st.session_state
    job = state.get("sheet_save_job")
    future = job.get("future") if job else None
    if future is None or not future.done():
        return
    try:
        saved, stamp, digest = future.result()
    except ValueError as error:
        state.saved_notice = str(error)
    except BrokenProcessPool:
        analysis_save_executor.clear()
        state.saved_notice = "엑셀 파일 저장을 완료할 수 없습니다. 다시 시도해 주세요."
    except Exception:
        state.saved_notice = "엑셀 파일을 저장할 수 없습니다. 저장 폴더와 파일을 확인해 주세요."
    else:
        token, source_id = job["source"]
        saved_token = (True, saved, stamp)
        if state.get("workbook_token") == token or (
            token[0] and state.get("workbook_token") == saved_token
        ):
            state.saved_sheet_checkpoint = {
                "target": (source_id, saved, stamp),
                "digest": digest,
                "frame": job["frame"],
                "date_formats": job["date_formats"],
                "word_rules": job.get("word_rules", {}),
            }
            if analysis := job.get("analysis"):
                entry = source_id[1], analysis[0]
                state.setdefault("analysis_history", {})[entry] = analysis[1]
                if state.get("source_id") == source_id:
                    state.active_saved_analysis = entry
                    state.saved_analysis_picker = entry
            if not token[0]:
                state.uploaded_save_snapshot = token, saved, stamp
            reopened_target = (
                state.get("source_id") == source_id and state.source_version != job["source_version"]
                and state.working is state.raw and state.date_formats == state.raw_date_formats
            )
            if token[0] and state.get("saved_source") == token[1] and not reopened_target:
                state.workbook_token = saved_token
                state.pop("detached_saved_content", None)
        analysis = job.get("analysis")
        state.saved_notice = f"‘{analysis[0]}’ 분석 저장 완료" if analysis else f"{saved} 저장 완료"
    intent = state.sheet_save_intent
    if intent.get("source") == job["source"]:
        intent.pop("source", None)
    state.pop("sheet_save_job", None)


@st.fragment(run_every=0.25)
def poll_sheet_save():
    job = st.session_state.get("sheet_save_job")
    future = job.get("future") if job else None
    if future is not None and future.done():
        st.rerun()


def remove_saved_workbook(name, stamp):
    state = st.session_state
    if (job := state.get("sheet_save_job")) and job["name"] == name:
        raise ValueError("저장이 끝난 후 이 파일을 삭제해 주세요.")
    detach = state.get("saved_source") == name and state.get("source_id") and not state.get("detached_saved_content")
    if detach:
        if state.workbook_token != (True, name, stamp):
            raise ValueError("열린 저장본이 변경되었습니다. 이 파일을 다시 연 뒤 삭제해 주세요.")
        content = open_workbook(name)
    delete_workbook(name, stamp)
    if detach:
        state.detached_saved_content = (stamp, content)
    state.pop("saved_delete_request", None)


@st.dialog("저장 목록", width="large")
def saved_workbook_manager():
    st.html("""
        <style>
        [data-testid="stDialog"] > div:has(> [role="dialog"] .st-key-saved-workbook-dialog) {
            width: min(38rem, calc(100% - 2rem));
        }
        [role="dialog"]:has(.st-key-saved-workbook-dialog) {
            width: 100%;
            max-height: calc(100dvh - 2rem);
        }
        [role="dialog"]:has(.st-key-saved-workbook-dialog) > h2 {
            flex: none;
            padding: .75rem 3rem .75rem 1rem;
            border-bottom: 1px solid var(--st-border-color, currentColor);
            background: var(--st-secondary-background-color);
            font-size: 1rem;
        }
        [role="dialog"]:has(.st-key-saved-workbook-dialog) > button[aria-label="Close"] {
            top: .75rem;
            right: 1rem;
        }
        [role="dialog"]:has(.st-key-saved-workbook-dialog) > div {
            min-height: 0;
            padding: 1rem;
            overflow-y: auto;
        }
        .st-key-saved-workbook-rows {
            width: auto;
            max-width: none;
            max-height: 52dvh;
            overflow-y: auto;
            padding: 2px;
            margin: -2px;
            row-gap: .5rem;
        }
        .st-key-saved-workbook-rows [data-testid="stHorizontalBlock"] {
            display: grid;
            grid-template-columns: minmax(0, 1fr) repeat(4, minmax(4.75rem, max-content));
            gap: .5rem;
            align-items: center;
        }
        .st-key-saved-workbook-rows [data-testid="stColumn"] {
            width: 100%;
            min-width: 0;
        }
        .st-key-saved-workbook-dialog [data-testid="stText"],
        .st-key-saved-workbook-dialog [data-testid="stText"] span {
            white-space: normal;
            overflow-wrap: anywhere;
        }
        .st-key-saved-workbook-confirm {
            border-top: 1px solid var(--st-border-color, currentColor);
            padding-top: .75rem;
        }
        @media (max-width: 640px) {
            .st-key-saved-workbook-rows [data-testid="stHorizontalBlock"] {
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }
            .st-key-saved-workbook-rows [data-testid="stColumn"]:first-child {
                grid-column: 1 / -1;
            }
        }
        </style>
    """)
    with st.container(key="saved-workbook-dialog"):
        saved_workbook_list()


def saved_workbook_list():
    state = st.session_state
    try:
        files = list_workbooks()
        default = get_default_workbook()
    except (OSError, sqlite3.Error):
        st.text("저장한 엑셀 파일 목록을 불러올 수 없습니다.")
        return
    if not files:
        st.text("저장된 파일이 없습니다.")
        return
    with st.container(key="saved-workbook-rows", gap="small"):
        saved_workbook_rows(files, state, default)
    if request := state.get("saved_delete_request"):
        with st.container(key="saved-workbook-confirm", gap="small"):
            confirm_saved_workbook_delete(*request)


def saved_workbook_rows(files, state, default):
    for file in files:
        name = file.name
        filename, default_cell, open_cell, download_cell, delete_cell = st.columns(
            [5, 1.6, 1, 1.4, 1], vertical_alignment="center",
        )
        filename.text(f"{name} · 기본" if name == default else name)
        if default_cell.button("기본 해제" if name == default else "기본으로 지정",
                               key=f"default_saved_{name}", width="stretch"):
            try:
                set_default_workbook(None if name == default else name)
            except (OSError, ValueError, sqlite3.Error):
                st.toast("기본 파일 설정을 저장할 수 없습니다. 다시 시도해 주세요.")
            else:
                st.rerun(scope="fragment")
        if open_cell.button("열기", key=f"open_saved_{name}", width="stretch"):
            if state.get("saved_source") != name or not state.get("source_id") or state.get("detached_saved_content"):
                select_workbook(name)
            st.rerun()
        download_cell.download_button(
            "다운로드", data=lambda name=name: open_workbook(name), file_name=name,
            mime=EXCEL_MIME, key=f"download_workbook_{name}", on_click="ignore", width="stretch",
        )
        if delete_cell.button("삭제", key=f"delete_saved_{name}", width="stretch"):
            try:
                state.saved_delete_request = (name, saved_workbook_stamp(name))
            except (OSError, ValueError):
                state.pop("saved_delete_request", None)
                st.toast("선택한 저장본을 찾을 수 없습니다.")


def confirm_saved_workbook_delete(name, stamp):
    state = st.session_state
    with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
        st.button("취소", key="cancel_saved_delete", on_click=state.pop, args=("saved_delete_request", None))
        if st.button("삭제 확인", key="confirm_saved_delete", type="primary"):
            try:
                remove_saved_workbook(name, stamp)
            except ValueError as error:
                st.toast(str(error))
            except (OSError, sqlite3.Error):
                st.toast("저장본을 삭제할 수 없습니다. 파일이 열려 있는지 확인해 주세요.")
            else:
                st.rerun(scope="fragment")


@st.fragment
def current_sheet_preview():
    state = st.session_state
    version = state.source_version
    total = len(state.working)
    page_size = 25
    page_count = max(1, math.ceil(total / page_size))
    previous_version, previous_page = state.get("sheet_preview_position", (version, 1))
    page = min(previous_page, page_count) if version == previous_version else 1
    state.sheet_preview_position = (version, page)
    start = (page - 1) * page_size
    end = min(start + page_size, total)

    def change_page(target):
        if state.source_version == version:
            state.sheet_preview_position = (version, target)

    st.html(f"""
        <style>
            .preview-counts {{ display: flex; flex-wrap: wrap; gap: 8px 16px; margin: 0; }}
            .preview-counts > div {{ display: flex; align-items: baseline; gap: 8px; flex: 1 0 9rem; }}
            .preview-counts dt, .preview-counts dd {{ margin: 0; line-height: 1.5; }}
            .preview-counts dd {{ font-weight: 600; font-variant-numeric: tabular-nums; }}
        </style>
        <dl class="preview-counts" aria-label="데이터 미리보기 요약">
            <div><dt>원본 행</dt><dd>{len(state.raw):,}</dd></div>
            <div><dt>현재 행</dt><dd>{len(state.working):,}</dd></div>
            <div><dt>열</dt><dd>{len(state.raw.columns):,}</dd></div>
        </dl>
    """)
    # The existing grid zoom renders 770 layout pixels at 660 screen pixels.
    height = min(770, (max(1, end - start) + 1) * 32 + 2)
    with st.container(key="sheet-preview-grid"):
        show_table(state.working.iloc[start:end], date_formats=state.date_formats, hide_index=True,
                   height=height, row_height=32, key=f"sheet_preview_{version}")
    if page_count > 1:
        show_preview_pager(page, page_count, change_page)
    if not total:
        st.caption("선택한 시트에 데이터 행이 없습니다.")


def cached_calculation(name, key, calculate, *args):
    state = st.session_state
    if state.get("calculation_revision") != state.revision:
        state.calculation_cache = {}
        state.calculation_revision = state.revision
    cache = state.calculation_cache
    entry = cache.get(name)
    if entry is not None and entry[0] == key:
        return entry[1]
    result = calculate(*args)
    cache[name] = (key, result)
    return result


def eda_columns():
    state = st.session_state
    return [name for original, name in zip(state.raw.columns, state.working.columns)
            if original.strip() != "등록번호"]


def analysis_columns_for_sheet():
    state = st.session_state
    selection_id = (*state.workbook_id, state.source_id[1])
    stored = state.get("analysis_columns_by_sheet", {}).get(selection_id)
    if stored is None:
        return eda_columns()
    working_names = dict(zip(state.raw.columns, state.working.columns))
    return [working_names[name] for name in stored if name in working_names]


def remember_analysis_columns(columns):
    state = st.session_state
    selection_id = (*state.workbook_id, state.source_id[1])
    original_names = dict(zip(state.working.columns, state.raw.columns))
    state.setdefault("analysis_columns_by_sheet", {})[selection_id] = [original_names[name] for name in columns]
    state.analysis_columns = columns


def remap_column_selections(mapping):
    state = st.session_state
    version = state.source_version
    summary_key = f"summary_{version}_"
    state.analysis_columns = [mapping.get(name, name) for name in state.analysis_columns]
    updates = state.get("analysis_widget_updates", {}).copy()
    for suffix in ("raw_columns", "stat_columns", "groups", "corr_columns"):
        key = summary_key + suffix
        if key in state:
            updates[key] = [mapping.get(name, name) for name in state[key]]
    for key in (f"frequency_{version}", *(summary_key + suffix for suffix in
                ("target", "target_draft", "matrix_row", "matrix_col", "chart_x", "chart_y", "raw_chart_x", "raw_chart_y"))):
        if key in state:
            updates[key] = mapping.get(state[key], state[key])
    state.analysis_widget_updates = updates
    state.summary_column_renames = mapping


def edit_column_overview(overview):
    state = st.session_state
    if notice := state.pop("eda_type_notice", None):
        st.toast(notice)
    display = overview.rename(columns={"열": "열 이름"})
    display["유형"] = display["유형"].replace({"텍스트/범주": "텍스트"})
    type_choices = list(COLUMN_TYPE_CONVERSIONS)
    if display["유형"].eq("논리값").any():
        type_choices.append("논리값")
    edited = st.data_editor(
        display, hide_index=True, key=f"eda_rename_{state.revision}_{hash(tuple(overview['열']))}",
        disabled=[name for name in display.columns if name not in {"열 이름", "유형"}],
        column_config={
            "열 이름": st.column_config.TextColumn(width=250),
            "유형": st.column_config.SelectboxColumn(
                options=type_choices, required=True,
            ),
        },
    )
    draft = edited["열 이름"].fillna("")
    requested = draft.where(draft.eq(display["열 이름"]), draft.str.strip())
    changed = requested.ne(display["열 이름"])
    type_changes = {
        column: target for column, target, current in zip(overview["열"], edited["유형"], display["유형"])
        if target != current
    }
    with st.container(key="eda-rename-action"):
        apply = st.button("적용", key="apply_column_names", type="primary",
                          disabled=not (changed.any() or type_changes))
    source = (state.workbook_token, state.source_id)
    intent = state.sheet_save_intent
    save_requested = intent.get("source") == source
    if not apply and not (save_requested and (changed.any() or type_changes)):
        return
    # Leave the workbook untouched if any draft edit fails validation.
    intent.pop("source", None)
    mapping = dict(zip(overview.loc[changed, "열"], requested[changed]))
    names = [mapping.get(name, name) for name in state.working.columns]
    if not all(names):
        st.toast("열 이름을 입력해 주세요.")
        return
    if len(names) != len(set(names)):
        st.toast("이미 있는 열 이름입니다.")
        return

    working = state.working
    formats = state.date_formats.copy()
    failures = []
    for column, target in type_changes.items():
        action = COLUMN_TYPE_CONVERSIONS.get(target)
        if action is None:
            st.toast(f"{column} 열은 숫자, 날짜, 텍스트 중에서 선택해 주세요.")
            return
        try:
            converted, _ = preprocess(working, action, column)
        except (TypeError, ValueError, OverflowError):
            st.toast(f"{column} 열을 {target} 유형으로 변환할 수 없습니다.")
            return
        result = converted[column]
        if not result.notna().any():
            st.toast(f"{column} 열에 {target} 유형으로 변환할 수 있는 값이 없습니다.")
            return
        missing = int((working[column].notna() & result.isna()).sum())
        if missing:
            failures.append(f"{mapping.get(column, column)} {missing:,}개")
        if target != "날짜":
            formats.pop(column, None)
        working = converted

    state.working = working.rename(columns=mapping) if mapping else working
    state.date_formats = {mapping.get(name, name): style for name, style in formats.items()}
    if mapping:
        remap_column_selections(mapping)
    if failures:
        state.eda_type_notice = f"변환할 수 없는 값을 결측값으로 처리했습니다. {', '.join(failures)}"
    if save_requested:
        intent["source"] = source
    state.revision += 1
    st.rerun()


def numeric_overview(frame, statistics):
    order = ["count", "mean", "중앙값", "최빈값", "std", "min", "25%", "50%", "75%", "max"]
    labels = {"count": "건수", "mean": "평균", "std": "표준편차", "min": "최소값", "max": "최대값"}
    display = statistics.reindex(columns=order)
    if not statistics.empty:
        display["중앙값"] = statistics["50%"]
        display["최빈값"] = frame[statistics.index].apply(smallest_mode)
    return display.rename(columns=labels).rename_axis("열").reset_index()


def eda_preprocessing_panel():
    state = st.session_state
    selected = eda_columns()
    if not state.eda or not selected:
        return None

    frame = state.working[selected]
    eda_key = tuple(selected)
    columns, statistics = cached_calculation("eda_statistics", eda_key, profile, frame)
    if state.get("eda_result_tab") not in ("컬럼요약", WORD_FREQUENCY):
        state.eda_result_tab = "컬럼요약"
    with st.container(key="eda-results"):
        overview_tab, words_tab = st.tabs(["컬럼요약", WORD_FREQUENCY], key="eda_result_tab", on_change="rerun")
        with st.container(horizontal=True, vertical_alignment="center", key="eda-overview-toolbar"):
            edit_columns = st.toggle("열 이름·유형 편집", key=f"eda_edit_columns_{state.source_version}")
    with overview_tab:
        numeric = cached_calculation("eda_numeric_overview", eda_key, numeric_overview, frame, statistics)
        overview = columns.merge(numeric, on="열", how="left", validate="one_to_one")
        frequency_key = f"frequency_{state.source_version}"
        name = state.get(frequency_key)
        if name not in selected:
            name = state[frequency_key] = selected[0]
        with st.container(key="eda-overview-grid"):
            if edit_columns:
                edit_column_overview(overview)
            else:
                display = overview.rename(columns={"열": "열 이름"})
                display["유형"] = display["유형"].replace({"텍스트/범주": "텍스트"})
                grid_key = f"eda_overview_{state.source_version}_{state.revision}"
                selected_row = selected.index(name)

                def select_overview_row():
                    cells = state[grid_key].selection.cells
                    if cells and 0 <= cells[0][0] < len(selected):
                        state[frequency_key] = selected[cells[0][0]]

                number_formats = {
                    column: lambda value: str(value).removesuffix(".0")
                    for column in display.select_dtypes(include="number")
                }
                styled = display.style.format(number_formats, na_rep="None").set_properties(
                    subset=pd.IndexSlice[[display.index[selected_row]], :],
                    **{"background-color": "rgba(255, 255, 0, 0.5)"},
                )
                st.dataframe(
                    styled, hide_index=True, key=grid_key,
                    on_select=select_overview_row, selection_mode="single-cell",
                    selection_default={"selection": {"cells": [(selected_row, "열 이름")]}},
                    column_config={"열 이름": st.column_config.TextColumn(width=250)},
                )

        counts = cached_calculation(
            "eda_frequency", (eda_key, name), lambda series: series.value_counts(dropna=True), frame[name],
        )
        frequency = counts[counts.gt(0)].rename("건수").rename_axis("값").reset_index()
        missing_count = int(frame[name].isna().sum())
        date_style = state.date_formats.get(name)
        preprocessing_controls(name)
        with st.container(key="eda-frequency-grid"):
            show_frequency_table(frequency, missing_count, date_style, name)

    if words_tab.open:
        with words_tab:
            edit_word_frequency(frame)
    return columns


def word_scope():
    state = st.session_state
    return (*state.workbook_id, state.source_id[1])


def saved_word_rules():
    state = st.session_state
    applied = state.get("word_rules_by_sheet", {}).get(word_scope(), {})
    # Use the column names that are actually written into the saved sheet.
    return {current: applied[original][0].copy()
            for original, current in zip(state.raw.columns, state.working.columns) if original in applied}


def text_column_tabs(frame):
    state = st.session_state
    original_names = dict(zip(state.working.columns, state.raw.columns))
    return {name: original_names[name] for name in frame if column_kind(frame[name]) == "텍스트/범주"}


def word_counts(frame, column):
    return cached_calculation(("word_counts", column), column, count_words, frame[column])


def open_word_analysis(column):
    state = st.session_state
    state.workflow_stage = "데이터 분석"
    state[f"summary_{state.source_version}_source"] = WORD_FREQUENCY
    state[f"summary_{state.source_version}_word_columns"] = column


def edit_word_frequency(frame):
    state = st.session_state
    columns = text_column_tabs(frame)
    if not columns:
        st.caption("분석할 텍스트 열이 없습니다.")
        return
    tabs_key = f"eda_word_columns_{state.source_version}"
    if state.get(tabs_key) not in columns:
        state[tabs_key] = next(iter(columns))
    scope = word_scope()
    applied = state.setdefault("word_rules_by_sheet", {}).setdefault(scope, {})
    drafts = state.setdefault("word_drafts_by_sheet", {}).setdefault(scope, {})
    for column, tab in zip(columns, st.tabs(list(columns), key=tabs_key, on_change="rerun")):
        if not tab.open:
            continue
        original = columns[column]
        counts = word_counts(frame, column)
        rules, generation = applied.get(original, ({}, 0))
        groups = word_groups(counts, rules)
        with tab:
            if not groups:
                st.caption("집계할 단어가 없습니다.")
                continue
            actions = st.container(horizontal=True)
            editor_key = f"word_editor_{state.source_version}_{state.revision}_{original!r}_{generation}"
            if editor_key not in state or state.get("word_editor_seed_key") != editor_key:
                state.word_editor_seed_key = editor_key
                state.word_editor_seed = drafts.get(original, {})
            default = state.word_editor_seed
            display = pd.DataFrame([
                (group.word, group.count, *default.get((group.word, group.enabled), ("", group.enabled)))
                for group in groups
            ], columns=["단어", "빈도", "치환", "사용/안함"])
            with st.container(key="eda-word-grid"):
                edited = st.data_editor(
                    display, key=editor_key, hide_index=True, disabled=["단어", "빈도"],
                    column_config={"사용/안함": st.column_config.CheckboxColumn(required=True)},
                )
            changes = list(zip(edited["치환"].fillna(""), edited["사용/안함"], strict=True))
            drafts[original] = {
                (group.word, group.enabled): (replacement, enabled)
                for group, (replacement, enabled) in zip(groups, changes, strict=True)
                if replacement or enabled != group.enabled
            }
            apply = actions.button("적용", type="primary", key="apply_word_frequency")
            can_analyze = generation > 0 and any(group.enabled for group in groups)
            actions.button("적용 결과 보기", disabled=not can_analyze, key="open_word_analysis",
                           on_click=open_word_analysis, args=(column,))
            if apply:
                try:
                    updated = apply_word_edits(groups, changes, rules)
                except ValueError as error:
                    st.toast(str(error))
                else:
                    applied[original] = (updated, generation + 1)
                    drafts.pop(original, None)
                    st.rerun()


def display_word_summary(frame, key):
    state = st.session_state
    columns = text_column_tabs(frame)
    applied = state.get("word_rules_by_sheet", {}).get(word_scope(), {})
    tables = {}
    for column, original in columns.items():
        if original in applied:
            rules, generation = applied[original]
            table = cached_calculation(
                ("word_table", column), (column, generation), word_table, word_counts(frame, column), rules,
            )
            if not table.empty:
                tables[column] = (table, generation)
    if not tables:
        st.caption("EDA/전처리의 단어빈도 탭에서 적용해 주세요.")
        return None
    tabs_key = key + "word_columns"
    if state.get(tabs_key) not in tables:
        state[tabs_key] = next(iter(tables))
    for column, tab in zip(tables, st.tabs(list(tables), key=tabs_key, on_change="rerun")):
        if tab.open:
            table, generation = tables[column]
            with tab:
                show_copy_table(table)
                with st.container(key="analysis-summary-grid"):
                    show_table(table, hide_index=True, black_text=True)
            return column, table, generation
    return None


def show_frequency_table(frequency, missing_count, date_style, column):
    state = st.session_state
    preprocess_key = f"preprocess_{state.source_version}_{column!r}_"
    table_key = f"frequency_grid_{state.source_version}_{state.revision}_{column!r}"
    values = frequency["값"]

    def copy_frequency_value():
        cells = state[table_key]["selection"]["cells"]
        if cells and state.get(preprocess_key + "operation") == REPLACE_VALUE:
            row, field = cells[0]
            if field == "값" and 0 <= row < len(values):
                state[preprocess_key + "original"] = str(values.iloc[row])

    selection = {}
    if state.get(preprocess_key + "operation") == REPLACE_VALUE:
        selection = {"key": table_key, "selection_mode": "single-cell", "on_select": copy_frequency_value}

    if not missing_count:
        show_table(frequency, date_formats={"값": date_style} if date_style else None,
                   hide_index=True, **selection)
        return

    display_values = values
    kind = column_kind(values)
    if kind == "날짜":
        pattern = {"yyyy-mm-dd": "%Y-%m-%d", "mm-dd": "%m-%d", "dd": "%d"}
        display_values = values.dt.strftime(pattern[date_style]) if date_style else values.astype("string")
    elif kind == "숫자":
        display_values = values.map(lambda value: str(value).removesuffix(".0"))
    frequency = frequency.assign(값=display_values.astype("string"))
    frequency.loc[len(frequency)] = ["null", missing_count]
    st.dataframe(frequency, hide_index=True, column_config={
        "값": st.column_config.TextColumn(alignment="right" if kind == "숫자" else "left"),
    }, **selection)


def preprocessing_controls(column):
    state = st.session_state
    formats = state.date_formats
    original_formats = state.raw_date_formats
    edited = state.working is not state.raw or formats != original_formats
    series = state.working[column]
    excluded = {"결측행 제거", "중복행 제거", *COLUMN_TYPE_CONVERSIONS.values()}
    options = tuple(action for action in cached_calculation("preprocess_options", column, preprocessing_options, series)
                    if action not in excluded)
    apply = False
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="preprocessing-toolbar"):
        if options:
            key = f"preprocess_{state.source_version}_{column!r}_"
            if state.get(key + "operation") not in options:
                state[key + "operation"] = options[0]
            current = formats.get(column)
            original = replacement = None
            operation = st.selectbox(
                "전처리 작업", options, key=key + "operation", label_visibility="collapsed", width=200,
            )
            disabled = False
            if operation == REPLACE_VALUE:
                st.markdown("기존 값", width="content")
                original = st.text_input("기존 값", key=key + "original", label_visibility="collapsed", width=150)
                st.markdown("바꿀값", width="content")
                replacement = st.text_input("바꿀값", key=key + "replacement", label_visibility="collapsed", width=150)
                disabled = not original or not replacement
            elif operation == FILL_MISSING:
                st.markdown("채울 값", width="content")
                replacement = st.text_input("채울 값", key=key + "fill", label_visibility="collapsed", width=150)
                disabled = not replacement.strip()
            elif operation == DATE_DISPLAY:
                st.markdown("표시 형식", width="content")
                replacement = st.selectbox(
                    "표시 형식", list(DATE_FORMATS), index=list(DATE_FORMATS).index(current or "yyyy-mm-dd"),
                    format_func=DATE_FORMATS.__getitem__, key=f"{key}format_{state.revision}",
                    label_visibility="collapsed", width=150,
                )
            apply = st.button("적용", type="primary", disabled=disabled)
        reset = st.button("원본으로 초기화", key="preprocessing-reset", disabled=not edited)
    if reset:
        original_names = dict(zip(state.working.columns, state.raw.columns))
        if any(current != original for current, original in original_names.items()):
            remap_column_selections(original_names)
        state.working = state.raw
        state.date_formats = original_formats
        state.revision += 1
        st.rerun()

    if not apply:
        return
    try:
        updated, _ = preprocess(state.working, operation, column, original, replacement)
    except (TypeError, ValueError, OverflowError) as error:
        st.error(str(error))
        return
    state.working = updated
    if operation == DATE_DISPLAY:
        state.pop(key + "original", None)
    if current and column_kind(updated[column]) != "날짜":
        state.date_formats = {name: value for name, value in formats.items() if name != column}
    state.revision += 1
    st.rerun()


def summary_scope_controls(key, mode, numeric, options):
    state = st.session_state
    correlation = mode == "상관계수"
    crosstab = mode == "크로스탭"
    kind_key = key + "corr_kind"
    if state.get(kind_key) not in ACTIVE_CORRELATION_KINDS:
        state[kind_key] = "열 간 상관"
    kind = state[kind_key] if correlation else mode
    kind_options = CORRELATION_KINDS if correlation else (("", "선택 안 함", True), *CORRELATION_KINDS)
    numeric_matrix = correlation and kind == "열 간 상관"
    category_matrix = crosstab or (correlation and not numeric_matrix)
    columns_key = key + "corr_columns"
    if columns_key not in state:
        state[columns_key] = numeric[:2]
    else:
        selected = [name for name in state[columns_key] if name in numeric]
        if selected != state[columns_key]:
            state[columns_key] = selected

    with st.container(key="summary-scope-row"):
        with st.container(horizontal=True, key="matrix-fields", vertical_alignment="center"):
            show_summary_select("집계 방식", SUMMARY_MODES, mode, key + "mode_picker", state_key=key + "source")
            show_summary_select("분석 유형", kind_options, kind if correlation else "", key + "correlation_picker",
                                disabled=not correlation, state_key=kind_key)
            selected = st.multiselect("분석할 열", numeric, key=columns_key, wrap=False,
                                      disabled=not numeric_matrix or not numeric, placeholder="숫자 열 선택")

        with st.container(horizontal=True, key="cross-fields", vertical_alignment="center"):
            row_key, col_key, unit_key = (key + suffix for suffix in ("matrix_row", "matrix_col", "matrix_unit"))
            if state.get(row_key) is not None and state[row_key] not in options:
                state[row_key] = None
            left = st.selectbox("행 기준", options, index=None, disabled=not category_matrix,
                                key=row_key, placeholder="선택 안 함")
            right_options = [name for name in options if name != left]
            if state.get(col_key) is not None and state[col_key] not in right_options:
                state[col_key] = None
            right = st.selectbox("열 기준", right_options, index=None, disabled=not category_matrix,
                                 key=col_key, placeholder="선택 안 함")
            if crosstab and state.get(unit_key) is None:
                state[unit_key] = "건수"
            unit = st.selectbox("표시값", ["건수", "행 %", "열 %"], index=None, disabled=not crosstab,
                                key=unit_key, placeholder="선택 안 함")

    if correlation or crosstab:
        if category_matrix:
            selected = [left, right] if left is not None and right is not None else []
        draft = MatrixSpec(kind, tuple(selected), unit or "건수")
        state[key + "matrix_draft"] = draft
        return draft
    return None


def summary_controls(frame, key):
    state = st.session_state
    numeric = [name for name in frame.columns if column_kind(frame[name]) == "숫자"]
    mode_key = key + "source"
    if state.get(mode_key) not in ACTIVE_SUMMARY_MODES:
        legacy_column_means = state.get(mode_key) == "그룹" and state.get(key + "column_means_selected")
        prior_mode = state.get(key + "active_mode")
        state[mode_key] = "열별" if legacy_column_means else (
            prior_mode if prior_mode in ACTIVE_SUMMARY_MODES else "그룹별"
        )
    mode = state[mode_key]
    raw, per_column = mode == "원본", mode == "열별"
    matrix = mode in ("크로스탭", "상관계수")
    word_mode = mode == WORD_FREQUENCY
    options = list(frame.columns)
    selected = []
    limit = 3 if mode == "그룹별" else None
    choose_columns = not matrix and not word_mode
    selection_key = key + {"원본": "raw_columns", "열별": "stat_columns", "그룹별": "groups"}.get(mode, "inactive_columns")
    if choose_columns:
        default = state.get(selection_key, [])
        # Keep selections from sessions using the previous select-all marker.
        if per_column:
            legacy_all = key + "all_columns"
            while legacy_all in options:
                legacy_all += "_"
            if legacy_all in default:
                default = options
        selected = [name for name in default if name in frame][:limit]
        state[selection_key] = selected
        state[key + "active_mode"] = mode

    with st.container(key="summary-panel-heading"):
        title_cell, available_cell = st.columns(2, vertical_alignment="center")
        title_cell.subheader("요약표")
        with available_cell, st.container(key="summary-available-columns"):
            show_summary_column_checks(options, selected, selection_key, key=key + "column_checks",
                                       limit=limit, select_all=per_column, disabled=not choose_columns)

    controls = st.container(key="summary-controls")
    with controls:
        matrix_draft = summary_scope_controls(key, mode, numeric, options)
    columns = selected
    all_selected = per_column and bool(options) and len(columns) == len(options)
    if per_column:
        state[key + "column_means_selected"] = all_selected
    candidates = [name for name in numeric if name not in columns] if mode == "그룹별" else []
    has_numeric = bool(candidates) if mode == "그룹별" else (
        any(name in numeric for name in columns) if columns else bool(numeric)
    )
    uses_methods = choose_columns and not raw
    methods = (list(AGGREGATIONS) if has_numeric else [COUNT]) if uses_methods else []
    method_key = key + "methods_" + mode
    method_input = key + "method_input"
    method_draft = method_key + "_draft"
    if uses_methods:
        initial = ["평균"] if per_column and has_numeric else [COUNT]
        previous_methods = state.pop(method_key, state.get(method_draft, initial))
        draft = [item for item in previous_methods if item in methods]
        if per_column and previous_methods and not draft:
            draft = [COUNT]
    else:
        draft = []
    if state.get(method_input) != draft:
        state[method_input] = draft

    def remember_methods():
        state[method_draft] = state[method_input]

    target_key = key + "target"
    target_input = key + "target_input"
    target_draft = target_key + "_draft"

    def remember_target():
        state[target_draft] = state[target_input]

    with controls.container(key="summary-setup-row"):
        method_cell, metric_cell, action_cell = st.columns(3, gap=None, vertical_alignment="center")
        selected_methods = method_cell.multiselect(
            "계산 항목", methods, key=method_input, on_change=remember_methods,
            disabled=not uses_methods, placeholder="계산 항목 선택", wrap=False,
        )
        needs_metric = mode == "그룹별" and any(m != COUNT for m in selected_methods)
        if needs_metric:
            prior = state.pop(target_key, state.get(target_draft))
            if prior not in candidates:
                prior = None
        else:
            prior = None
        if state.get(target_input) != prior:
            state[target_input] = prior
        metric = metric_cell.selectbox(
            "비교열", candidates if needs_metric else [], index=None, key=target_input, on_change=remember_target,
            disabled=not needs_metric, placeholder="숫자 열 선택" if needs_metric else "선택 안 함",
        )
        if uses_methods:
            state[method_draft] = selected_methods
        if needs_metric:
            state[target_draft] = metric
        ready = (
            len(matrix_draft.columns) >= 2 if matrix else
            bool(columns) and (raw or bool(selected_methods)) and (not needs_metric or metric is not None)
        )
        create = action_cell.button("요약표 만들기", key=key + "manual", type="primary", disabled=not ready)
    if not create:
        return None
    if matrix:
        return matrix_draft
    if raw:
        return RawSummary(tuple(columns))
    first, *additional = selected_methods
    if per_column:
        order = () if all_selected and columns == options else tuple(columns)
        return ColumnSummarySpec(first, tuple(additional), order, include_empty=not all_selected)
    return SummarySpec(tuple(columns), first, metric, tuple(additional))


def chart_projection(summary):
    spec, result = summary["spec"], summary["result"]
    if isinstance(spec, (RawSummary, MatrixSpec)):
        return spec, result
    methods = (spec.aggregation, *spec.additional)
    labels = list(result.table.columns[len(spec.groups):])
    label = summary.get("measure")
    if label not in labels:
        label = labels[0]
    method = methods[labels.index(label)]
    projected = replace(spec, aggregation=method, additional=())
    if isinstance(projected, SummarySpec) and method == COUNT:
        projected = replace(projected, metric=None)
    table = result.table[[*spec.groups, label]].dropna(subset=[label])
    return projected, replace(result, table=table)



def request_analysis_save(title, properties, previous=None):
    state = st.session_state
    state.sheet_save_intent.update(
        source=(state.workbook_token, state.source_id), analysis=(title, properties, previous),
    )
    st.rerun()


def analysis_save_buttons(new_button, current_button, key, get_properties, *, ready):
    state = st.session_state
    disabled = not ready or bool(state.get("sheet_save_job"))
    active = state.get("active_saved_analysis")
    previous = state.get("analysis_history", {}).get(active) if active == state.get("saved_analysis_picker") else None
    if new_button.button("신규저장", key=key + "new_analysis", disabled=disabled):
        save_analysis_dialog(get_properties())
    if current_button.button("현재저장", key=key + "update_analysis", disabled=disabled or previous is None):
        request_analysis_save(active[1], get_properties(), previous)


@st.dialog("신규저장")
def save_analysis_dialog(properties):
    state = st.session_state
    with st.form("name-sheet-analysis"):
        title = st.text_input("분석 이름", max_chars=100).strip()
        if not st.form_submit_button("저장", type="primary"):
            return
    if not title:
        st.error("분석 이름을 입력해 주세요.")
    elif (state.source_id[1], title) in state.get("analysis_history", {}):
        st.error("같은 시트에 이미 저장한 분석 이름입니다.")
    elif state.get("sheet_save_job"):
        st.error("현재 저장이 끝난 뒤 다시 시도해 주세요.")
    else:
        request_analysis_save(title, properties)


def analysis_properties(summary):
    spec, result = summary["spec"], summary["result"]
    eligible = summary["scope"][1]
    if isinstance(spec, RawSummary):
        settings = {"mode": "raw", "columns": list(spec.columns)}
    elif isinstance(spec, ColumnSummarySpec):
        settings = {"mode": "columns", "columns": list(spec.columns or eligible),
                    "methods": [spec.aggregation, *spec.additional], "includeEmpty": bool(spec.columns) and spec.include_empty}
    elif isinstance(spec, MatrixSpec):
        settings = {"mode": "cross" if spec.mode == "크로스탭" else "corr", "columns": list(spec.columns),
                    "kind": "pearson" if spec.kind == "열 간 상관" else "phi", "unit": spec.unit}
    else:
        settings = {"mode": "group", "columns": list(spec.groups),
                    "methods": [spec.aggregation, *spec.additional], "comparison": spec.metric}
    chart, roles, _ = summary["editor_chart"]
    if isinstance(spec, MatrixSpec) and roles:
        slices = matrix_chart_slices(matrix_cells(result.table, spec), spec, chart)
        roles = (slices[roles[0]],)
    return {
        "summary": {**settings, "eligible": list(eligible)},
        "chart": {"type": CHART_TYPES[chart], "measure": summary.get("measure"),
                  "axis": roles[0] if roles else None, "secondary": roles[1] if len(roles) > 1 else None,
                  **summary["analysis_style"]},
    }


def analysis_save_slots():
    with st.container(horizontal=True, gap="small", width="content", wrap=False):
        return st.container(width="content"), st.container(width="content")


def chart_editor_actions(key, *, ready, style=True):
    save_png = st.button("PNG 저장", key=key + "save_png", disabled=not ready)
    save_style = st.button("스타일 저장", key=key + "save_style", disabled=not (ready and style))
    save_buttons = analysis_save_slots()
    reset_style = st.button("기본값 복원", key=key + "reset_style", disabled=not (ready and style))
    return save_png, save_style, reset_style, save_buttons


def chart_png_request(clicked):
    state = st.session_state
    if clicked:
        state.chart_png_request = state.get("chart_png_request", 0) + 1
        return state.chart_png_request
    return None


def render_analysis_editor(summary, key, preset_key, actions, get_properties, *, ready):
    state = st.session_state
    save_png, save_style, reset_style, save_buttons = actions
    preset_request = None
    if save_style or reset_style:
        state.chart_preset_request = state.get("chart_preset_request", 0) + 1
        preset_request = {"id": state.chart_preset_request, "action": "save" if save_style else "reset"}
    view = show_editor(
        summary["editor_chart"][2], summary["chart_revision"], key + "interactive_chart", summary.get("chart_style"),
        preset_key=preset_key, preset_request=preset_request, save_request=chart_png_request(save_png),
    )
    if view is not None:
        summary["chart_editor_view"], summary["analysis_style"] = view
    analysis_save_buttons(*save_buttons, key, get_properties, ready=ready and bool(summary.get("analysis_style")))


def draw_summary_chart(summary, result, spec, key):
    state = st.session_state
    raw = isinstance(spec, RawSummary)
    matrix = isinstance(spec, MatrixSpec)
    groups = [] if matrix else list(spec.columns if raw else spec.groups)
    table = matrix_cells(result.table, spec) if matrix else result.table
    if raw:
        groups = [name for name in groups if result.table[name].notna().any()]
    numeric = [name for name in groups if column_kind(result.table[name]) == "숫자"] if raw else []
    choices = (matrix_chart_choices(table, spec) if matrix else
               [CHOICE_BY_LABEL["산점도"]] if raw else available_charts(table, groups))
    if raw and (len(groups) < 2 or not numeric):
        st.info("산점도에 사용할 원본 열 두 개와 숫자 Y축을 선택해 주세요.")
        return None
    if not choices:
        st.caption("차트로 표시할 유효한 값이 없습니다." if matrix else "집계값을 유한한 숫자로 계산할 수 없습니다.")
        return None
    options = [choice.label for choice in choices]
    type_key = key + ("matrix_chart" if matrix else "chart")
    if matrix and state.get(type_key) not in options:
        state[type_key] = "히트맵"
    selected = "산점도" if raw else state.get(type_key)
    choice = CHOICE_BY_LABEL.get(selected) if selected in options else None
    slices = matrix_chart_slices(table, spec, selected) if matrix else {}
    roles_needed = int(bool(slices)) if matrix else (
        (2 if raw or len(groups) == 2 else 1) if choice and choice.primary else 0
    )
    with st.container(key="chart-role-row"):
        cells = st.columns(4, vertical_alignment="center")
        chart = cells[0].selectbox("차트 유형", options, key=key + "raw_chart_type") if raw else (
            cells[0].selectbox("차트 유형", options, key=type_key) if matrix else
            optional_column(cells[0], "차트 유형", options, type_key, "차트 선택")
        )
        roles = ()
        if matrix:
            if slices:
                summary["chart_slice_options"] = slices
            slice_options = summary.get("chart_slice_options", {})
            slice_key = key + "matrix_chart_slice"
            if slice_options and state.get(slice_key) not in slice_options:
                state[slice_key] = next(iter(slice_options))
            label = "항목" if spec.kind == "열 간 상관" else spec.columns[int(spec.unit == "열 %")]
            axis = cells[1].selectbox(label, list(slice_options), format_func=slice_options.__getitem__,
                                      index=0 if slice_options else None, key=slice_key,
                                      disabled=not slices, placeholder="선택 안 함")
            cells[2].selectbox("Y축 기준", [], disabled=True, placeholder="선택 안 함", key=key + "matrix_chart_y")
            if slices:
                roles = (axis,)
        else:
            prefix = key + "raw_" if raw else key
            x_options = [name for name in groups if any(name != y for y in numeric)] if raw else groups
            axis = required_chart_column(cells[1], (choice.primary if choice else "") or "X축 기준",
                                         x_options, prefix + "chart_x", disabled=not roles_needed)
            secondary = required_chart_column(
                cells[2], (choice.secondary if choice else "") or "Y축 기준",
                [name for name in (numeric if raw else groups) if name != axis],
                prefix + "chart_y", disabled=roles_needed < 2,
            )
            roles = (axis, secondary)[:roles_needed]
        with cells[-1], st.container(horizontal=True, gap="small", key="chart-actions"):
            draw = st.button("차트 그리기", key=key + "draw", type="primary",
                             disabled=chart is None or raw and len(roles) != 2)
            draw_error = None
            if draw:
                try:
                    update_summary_chart(summary, chart, roles)
                except ValueError as error:
                    draw_error = str(error)
            ready = summary.get("editor_chart", (None, None))[:2] == (chart, roles)
            actions = chart_editor_actions(key, ready=ready)
    if draw_error:
        st.error(draw_error)

    if editor_chart := summary.get("editor_chart"):
        chart, roles, model = editor_chart
        render_analysis_editor(summary, key, model.get("matrixStyleKey", "원본 산점도" if raw else chart),
                               actions, lambda: analysis_properties(summary), ready=ready)
        context = {"제목": model.get("defaultTitle", model["startTitle"]), "차트": chart}
        if raw:
            context.update({"선택 열": list(roles), "집계": "원본", "원본 전체 행 수": len(result.table),
                            "표시된 점 수": len(model["hours"]), "X축": roles[0], "Y축": roles[1]})
        elif matrix:
            context.update({"집계": spec.kind, "단위": model["matrixUnit"],
                            "X축": model["axisTitle"],
                            "Y축": model["seriesTitle"] if model["startType"] in ("heat", "bubble")
                            else "도수" if model["startType"] == "hist" else model["measureTitle"]})
        else:
            if not isinstance(spec, ColumnSummarySpec):
                context.update(report_evidence(result, list(spec.groups) + ([spec.metric] if spec.metric else []),
                                               None, spec.aggregation, len(state.working), preview_limit=5))
            else:
                context.update({"선택 열": list(spec.groups), "집계": spec.aggregation})
            context["차트"] = chart
            if roles:
                choice = CHOICE_BY_LABEL[chart]
                context[choice.primary] = roles[0]
                if len(roles) == 2:
                    context[choice.secondary] = roles[1]
            context["집계 결과 열"] = result.table.columns[-1]
        if edits := summary.get("chart_editor_view"):
            context["제목"] = edits.get("제목", context["제목"])
            for label in ("표시 유형", "표시 방향", "분할 변수"):
                if label in edits:
                    context[label] = edits[label]
            if "분할 변수" in edits:
                facet = edits["분할 변수"]
                context["날짜별 분할"] = (
                    facet != "없음" and facet in result.table and column_kind(result.table[facet]) == "날짜"
                )
            context["편집 설정"] = edits
        return context
    analysis_save_buttons(*actions[-1], key, None, ready=False)
    return None


def update_summary_chart(summary, chart, roles):
    state = st.session_state
    spec, result = chart_projection(summary)
    if isinstance(spec, MatrixSpec):
        cells = matrix_cells(result.table, spec)
        choices = matrix_chart_choices(cells, spec)
        if chart not in {choice.label for choice in choices}:
            raise ValueError("현재 요약표에서 그릴 수 있는 차트 유형을 선택해 주세요.")
        slices = matrix_chart_slices(cells, spec, chart)
        if (slices and (len(roles) != 1 or roles[0] not in slices)) or (not slices and roles):
            raise ValueError("차트에 사용할 기준 항목을 선택해 주세요.")
        model = matrix_chart_model(cells, spec, CHOICE_BY_LABEL[chart], roles[0] if roles else None)
    else:
        model = build_summary_chart_model(result, spec, chart, roles, state.get("date_formats", {}))
    revision = state.get("chart_editor_revision", 0) + 1
    state.chart_editor_revision = revision
    summary.update(editor_chart=(chart, roles, model), chart_revision=revision)
    summary.pop("chart_style", None)
    summary.pop("chart_editor_view", None)
    summary.pop("analysis_style", None)


def build_summary_chart_model(result, spec, chart, roles, formats):
    raw = isinstance(spec, RawSummary)
    groups = list(spec.columns if raw else spec.groups)
    choices = (CHOICE_BY_LABEL["산점도"],) if raw else available_charts(result.table, groups)
    if chart not in {choice.label for choice in choices}:
        raise ValueError("현재 요약표에서 그릴 수 있는 차트 유형을 선택해 주세요.")
    choice = CHOICE_BY_LABEL[chart]
    required = 0 if not choice.primary else (2 if raw or len(groups) == 2 else 1)
    if len(roles) != required or len(set(roles)) != required or any(name not in groups for name in roles):
        raise ValueError("차트에 사용할 서로 다른 축 열을 선택해 주세요.")
    if raw and column_kind(result.table[roles[1]]) != "숫자":
        raise ValueError("원본 산점도의 Y축에는 숫자 열을 선택해 주세요.")
    model = raw_scatter_model(result.table, *roles, formats) if raw else grouped_model(result.table, choice, roles, formats)
    if model is None:
        raise ValueError("두 축에 모두 값이 있는 행이 없습니다.")
    return model


def build_word_chart_model(table, chart, limit):
    choice = CHOICE_BY_LABEL[chart]
    if chart == "히스토그램":
        return grouped_model(table, choice, (), {})
    ranked = table.head(limit)
    words = ranked["단어"].tolist()
    frequencies = ranked["빈도"].tolist()
    if chart == "파이" and len(ranked) < len(table):
        words.append("기타 (나머지)" if "기타" in words else "기타")
        frequencies.append(int(table.iloc[limit:]["빈도"].sum()))
    return {
        "startType": choice.kind, "startTitle": choice.label, "chartTypes": [choice.kind],
        "startLayout": "그룹", "defaultTitle": "단어별 빈도", "axisTitle": "단어", "measureTitle": "빈도",
        "seriesTitle": "", "seriesNames": [""], "seriesKeys": [""], "hours": words,
        "categoryKeys": words, "axisNumbers": list(range(len(words))), "values": [frequencies],
    }


def draw_word_frequency_chart(word_summary, allowed, key):
    state = st.session_state
    column, table, generation = word_summary
    key += "word_"
    scope = state.revision, column, generation
    new_scope = scope != state.get(key + "scope")
    state[key + "scope"] = scope
    restored = state.pop(key + "restore", None)
    drawn = state.get(key + "drawn")

    type_key, limit_key = key + "chart_type", key + "limit"
    state.setdefault(type_key, state.get(key + "draft_type", WORD_CLOUD))
    limited = state[type_key] in WORD_LIMIT_CHARTS
    with st.container(key="chart-role-row"):
        cells = st.columns(3, vertical_alignment="center")
        chart = cells[0].selectbox("차트 유형", list(WORD_CHARTS), key=type_key)
        state[key + "draft_type"] = chart
        state.setdefault(limit_key, state.get(key + "draft_limit", DEFAULT_WORD_LIMIT))
        with cells[1], st.container(key="word-chart-limit"):
            word_limit = st.number_input("표시 단어 수", 1, 100, value=None, key=limit_key, disabled=not limited)
        if word_limit is not None:
            state[key + "draft_limit"] = word_limit
        limit = word_limit if limited else None
        valid = not limited or limit is not None
        configuration = scope, chart, limit
        if drawn and drawn["configuration"][0] != scope:
            state.pop(key + "drawn", None)
            drawn = None
        with cells[-1], st.container(horizontal=True, gap="small", key="chart-actions"):
            draw = st.button("차트 그리기", key=key + "draw", type="primary", disabled=not valid)
            if valid and (draw or new_scope or restored is not None):
                state.chart_editor_revision = state.get("chart_editor_revision", 0) + 1
                drawn = {"configuration": configuration, "chart_revision": state.chart_editor_revision}
                if chart == WORD_CLOUD:
                    if restored is not None:
                        state[key + "cloud_options"] = restored["options"]
                else:
                    model = build_word_chart_model(table, chart, limit)
                    if restored is not None:
                        model["analysisStyle"] = {
                            field: restored[field] for field in ("preset", "labels", "details")
                            if isinstance(restored.get(field), dict)
                        }
                    drawn["editor_chart"] = chart, (), model
                state[key + "drawn"] = drawn
            ready = bool(drawn and drawn["configuration"] == configuration)
            actions = chart_editor_actions(key, ready=ready, style=chart != WORD_CLOUD)
    save_png, _, _, save_buttons = actions
    if not drawn:
        analysis_save_buttons(*save_buttons, key, None, ready=False)
        st.info("차트 그리기를 눌러 주세요.")
        return None

    _, chart, limit = drawn["configuration"]
    properties = {"summary": {"mode": "words", "columns": [column], "eligible": list(allowed)}}
    if chart == WORD_CLOUD:
        options = show_wordcloud(
            table, column, drawn["chart_revision"], key + "cloud",
            state.get(key + "cloud_options"), save_request=chart_png_request(save_png),
        )
        if options is not None:
            state[key + "cloud_options"] = options
        properties["chart"] = {"type": "wordcloud", "options": options}
        analysis_save_buttons(*save_buttons, key, lambda: properties, ready=ready and options is not None)
        return {"차트": chart}

    def saved_properties():
        settings = {"type": WORD_CHARTS[chart], **drawn["analysis_style"]}
        if limit is not None:
            settings["wordLimit"] = limit
        return {**properties, "chart": settings}

    render_analysis_editor(drawn, key, chart, actions, saved_properties, ready=ready)
    context = {"차트": chart, **drawn.get("chart_editor_view", {})}
    if limit is not None:
        context["표시 단어 수"] = min(len(table), limit)
    return context


def required_chart_column(container, label, options, key, *, disabled=False):
    state = st.session_state
    if options and state.get(key) not in options:
        state[key] = options[0]
    return container.selectbox(label, options, key=key, index=0 if options else None, disabled=disabled,
                               placeholder="선택 안 함" if disabled else None)


def summary_result(frame, requested):
    if isinstance(requested, MatrixSpec):
        return cached_calculation("analysis_summary", requested, matrix_summary, frame, requested)
    if isinstance(requested, RawSummary):
        return AnalysisResult(frame[list(requested.columns)], None, len(frame), "표시할 원본 행이 없습니다.")
    methods = (requested.aggregation, *requested.additional)
    if isinstance(requested, ColumnSummarySpec):
        columns = list(requested.columns or frame.columns)
        return cached_calculation("analysis_summary", (requested, tuple(columns)), summarize_columns,
                                  frame[columns], methods, bool(requested.columns) and requested.include_empty)
    return cached_calculation("analysis_summary", requested, summarize_groups, frame,
                              list(requested.groups), requested.metric, methods)


def refresh_sheet_summary(previous, frame, scope, renames, key):
    state = st.session_state
    old = previous["spec"]

    def remap(columns):
        return tuple(renames.get(name, name) for name in columns)

    if isinstance(old, SummarySpec):
        metric = renames.get(old.metric, old.metric)
        if metric is not None and column_kind(frame[metric]) != "숫자":
            return None
        spec = replace(old, groups=remap(old.groups), metric=metric)
    else:
        spec = replace(old, columns=remap(old.columns))
        if isinstance(spec, MatrixSpec) and spec.kind == "열 간 상관":
            if any(column_kind(frame[name]) != "숫자" for name in spec.columns):
                return None

    result = summary_result(frame, spec)
    if result.table.empty:
        return None
    summary = {"scope": scope, "spec": spec, "result": result}
    old_columns = list(previous["result"].table.columns)
    if previous.get("measure") in old_columns:
        measure = result.table.columns[old_columns.index(previous["measure"])]
        summary["measure"] = state[key + "chart_measure"] = measure

    if prior_chart := previous.get("editor_chart"):
        chart, roles, _ = prior_chart
        if isinstance(spec, MatrixSpec):
            if roles:
                old_slices = matrix_chart_slices(matrix_cells(previous["result"].table, old), old, chart)
                new_slices = matrix_chart_slices(matrix_cells(result.table, spec), spec, chart)
                name = old_slices.get(roles[0])
                if spec.kind == "열 간 상관":
                    name = renames.get(name, name)
                roles = tuple(index for index, label in new_slices.items() if label == name)
                if len(roles) != 1:
                    return summary
                state[key + "matrix_chart_slice"] = roles[0]
        else:
            roles = remap(roles)
        try:
            update_summary_chart(summary, chart, roles)
        except ValueError:
            pass
        else:
            summary["editor_chart"][2]["refreshStyle"] = True
    return summary


def required_analysis_columns(properties):
    settings = properties["summary"]
    columns = settings.get("columns")
    required = [*columns] if isinstance(columns, list) else []
    return list(dict.fromkeys(
        name for name in [*required, settings.get("comparison")] if isinstance(name, str)
    ))


def relink_analysis_properties(properties, links):
    settings, chart = properties["summary"], properties["chart"]
    columns = [links.get(name, name) for name in settings["columns"]]
    eligible = list(dict.fromkeys(links.get(name, name) for name in settings["eligible"]))
    metric = settings.get("comparison")
    settings = {**settings, "columns": columns, "eligible": eligible, "comparison": links.get(metric, metric)}
    chart = chart.copy()
    if settings["mode"] in ("group", "raw", "corr"):
        for role in ("axis", "secondary"):
            if isinstance(name := chart.get(role), str) and name in links:
                chart[role] = links[name]
    if metric in links and isinstance(measure := chart.get("measure"), str):
        for method in settings.get("methods", []):
            label = f"{metric}({method})"
            if measure == label or (measure.startswith(label) and measure[len(label):].replace(" (집계)", "") == ""):
                chart["measure"] = f"{links[metric]}({method}){measure[len(label):]}"
                break
    return {"summary": settings, "chart": chart}


def close_analysis_relink():
    st.session_state.saved_analysis_picker = None


@st.dialog("분석 열 연결", on_dismiss=close_analysis_relink)
def relink_analysis_dialog(pending, missing, required, links=None, error=None):
    state = st.session_state
    version, entry, properties = pending
    if error:
        st.caption(error)
    unreserved = [name for name in state.working if name not in required]
    if len(unreserved) < len(missing):
        st.caption("연결할 열이 부족합니다.")
        return
    settings, chart = properties["summary"], properties["chart"]
    numeric = set()
    if isinstance(metric := settings.get("comparison"), str):
        numeric.add(metric)
    if settings.get("mode") == "corr":
        numeric.update(required)
    if settings.get("mode") == "raw" and isinstance(axis := chart.get("secondary"), str):
        numeric.add(axis)

    with st.form("analysis-column-links"):
        chosen = {}
        for original in missing:
            kind = "숫자" if original in numeric else "텍스트/범주" if settings.get("mode") == "words" else None
            candidates = [name for name in unreserved if kind is None or column_kind(state.working[name]) == kind]
            prior = (links or {}).get(original)
            chosen[original] = st.selectbox(
                original, candidates, index=candidates.index(prior) if prior in candidates else None,
                placeholder="열 선택", disabled=not candidates,
                key=f"analysis-link-{state.source_version}-{entry!r}-{original!r}",
            )
        if not st.form_submit_button("연결", type="primary"):
            return
    if None in chosen.values() or len(set(chosen.values())) != len(chosen):
        st.caption("빠진 열마다 서로 다른 현재 열을 선택해 주세요.")
        return
    state.pending_analysis_restore = version, entry, properties, chosen
    st.rerun()


def restore_saved_analysis():
    state = st.session_state
    pending = state.pop("pending_analysis_restore", None)
    if pending is None:
        return
    version, entry, properties, *submitted = pending
    sheet, title = entry
    if state.get("source_id") != (version, sheet):
        state.analysis_restore_notice = "저장한 분석의 시트를 열 수 없습니다."
        return
    required = required_analysis_columns(properties)
    missing = [name for name in required if name not in state.working]
    links = submitted[0] if submitted else None
    if missing and not links:
        relink_analysis_dialog((version, entry, properties), missing, required)
        return
    try:
        restored = relink_analysis_properties(properties, links) if links else properties
        linked_word_rules = None
        if links and properties["summary"].get("mode") == "words":
            original = properties["summary"]["columns"][0]
            linked_word_rules = state.get("sheet_word_rules", {}).get(original, {})
        restore_analysis_properties(restored, f"summary_{state.source_version}_", linked_word_rules=linked_word_rules)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        if missing and links:
            relink_analysis_dialog((version, entry, properties), missing, required, links, str(error))
        else:
            state.analysis_restore_notice = f"‘{title}’ 분석을 열 수 없습니다. {error}"
    else:
        state.active_saved_analysis = entry


def restore_analysis_properties(properties, key, *, linked_word_rules=None):
    state = st.session_state
    settings, chart = properties["summary"], properties["chart"]
    mode = settings.get("mode")
    if mode not in ANALYSIS_MODES:
        raise ValueError("지원하는 집계 방식이 아닙니다.")
    columns, eligible = settings.get("columns"), settings.get("eligible")
    if any(not isinstance(names, list) or any(not isinstance(name, str) for name in names)
           or len(set(names)) != len(names) for names in (columns, eligible)):
        raise ValueError("저장한 열 설정을 읽을 수 없습니다.")
    metric = settings.get("comparison")
    required = [*columns]
    if metric is not None:
        required.append(metric)
    missing = [name for name in required if not isinstance(name, str) or name not in state.working]
    if missing:
        raise ValueError(f"현재 시트에서 필요한 열을 찾을 수 없습니다. {', '.join(map(str, missing))}")
    eligible = list(dict.fromkeys([name for name in eligible if name in state.working] + required))
    frame = state.working[eligible]
    updates = {key + "source": ANALYSIS_MODES[mode]}
    if mode == "words":
        if len(columns) != 1 or columns[0] not in text_column_tabs(frame):
            raise ValueError("단어빈도에 사용할 텍스트 열이 필요합니다.")
        chart_label = next((label for label, kind in WORD_CHARTS.items() if kind == chart.get("type")), None)
        if chart_label is None:
            raise ValueError("저장한 단어빈도 차트 유형을 사용할 수 없습니다.")
        column = columns[0]
        original = text_column_tabs(frame)[column]
        word_rules = state.get("word_rules_by_sheet", {}).get(word_scope(), {})
        applied = word_rules.get(original)
        if applied is None and linked_word_rules is None:
            raise ValueError("현재 시트의 EDA/전처리에서 단어빈도를 적용해 주세요.")
        rules, _ = applied if applied is not None else (linked_word_rules, 1)
        if word_table(word_counts(frame, column), rules).empty:
            raise ValueError("현재 시트에서 집계할 단어가 없습니다.")
        if chart_label == WORD_CLOUD and not isinstance(chart.get("options"), dict):
            raise ValueError("워드 클라우드 설정을 읽을 수 없습니다.")
        if chart_label in WORD_LIMIT_CHARTS:
            limit = chart.get("wordLimit", DEFAULT_WORD_LIMIT)
            if type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError("표시 단어 수를 1~100 사이에서 선택해 주세요.")
            updates[key + "word_limit"] = limit
            updates[key + "word_draft_limit"] = limit
        if applied is None:
            state.setdefault("word_rules_by_sheet", {}).setdefault(word_scope(), {})[original] = (rules, 1)
        updates[key + "word_columns"] = column
        updates[key + "word_chart_type"] = chart_label
        updates[key + "word_restore"] = chart
        state.pop("guided_summary", None)
        remember_analysis_columns(eligible)
        state.update(updates)
        return

    if mode in ("group", "columns"):
        methods = settings.get("methods")
        if (not isinstance(methods, list) or not methods
                or any(not isinstance(name, str) or name not in AGGREGATIONS for name in methods)
                or len(set(methods)) != len(methods)):
            raise ValueError("저장한 계산 항목을 읽을 수 없습니다.")
        first, *additional = methods
        updates[key + "methods_" + ANALYSIS_MODES[mode]] = methods
        if mode == "group":
            numeric = [name for name in eligible if column_kind(frame[name]) == "숫자"]
            primary = next((method for method in methods if method != COUNT), COUNT)
            summary_spec(columns, primary, metric if primary != COUNT else None, eligible, numeric)
            spec = SummarySpec(tuple(columns), first, metric if primary != COUNT else None, tuple(additional))
            updates.update({key + "groups": columns, key + "target": spec.metric})
        else:
            if not columns:
                raise ValueError("항목별 집계에 사용할 열이 필요합니다.")
            spec = ColumnSummarySpec(first, tuple(additional), tuple(columns),
                                     include_empty=settings.get("includeEmpty", True) is True)
            updates[key + "stat_columns"] = columns
    elif mode == "raw":
        spec = RawSummary(tuple(columns))
        updates[key + "raw_columns"] = columns
    elif mode == "cross":
        unit = settings.get("unit", "건수")
        if len(columns) != 2 or unit not in ("건수", "행 %", "열 %"):
            raise ValueError("크로스탭의 기준 열과 표시값을 확인해 주세요.")
        spec = MatrixSpec("크로스탭", tuple(columns), unit)
        updates.update({key + "matrix_row": columns[0], key + "matrix_col": columns[1], key + "matrix_unit": unit})
    else:
        if (settings.get("kind") != "pearson" or len(columns) < 2
                or any(column_kind(frame[name]) != "숫자" for name in columns)):
            raise ValueError("열 간 상관에 사용할 숫자 열 두 개 이상이 필요합니다.")
        spec = MatrixSpec("열 간 상관", tuple(columns))
        updates.update({key + "corr_columns": columns, key + "corr_kind": spec.kind, key + "matrix_unit": "건수"})

    result = summary_result(frame, spec)
    if result.table.empty:
        raise ValueError(result.note or "현재 시트에서 요약표를 만들 수 없습니다.")
    restored = {"scope": (state.revision, tuple(eligible)), "spec": spec, "result": result}
    if not isinstance(spec, (RawSummary, MatrixSpec)) and spec.additional:
        measures = list(result.table.columns[len(spec.groups):])
        measure = chart.get("measure") or measures[0]
        if measure not in measures:
            raise ValueError("현재 요약표에서 저장한 차트 지표를 찾을 수 없습니다.")
        restored["measure"] = measure
        updates[key + "chart_measure"] = measure
    chart_label = next((label for label, kind in CHART_TYPES.items() if kind == chart.get("type")), None)
    roles = tuple(name for name in (chart.get("axis"), chart.get("secondary")) if name is not None)
    if any(not isinstance(name, str) for name in roles):
        raise ValueError("저장한 차트 축을 읽을 수 없습니다.")
    if isinstance(spec, MatrixSpec):
        slices = matrix_chart_slices(matrix_cells(result.table, spec), spec, chart_label)
        if slices:
            if len(roles) != 1 or roles[0] not in slices.values():
                raise ValueError("현재 데이터에서 저장한 차트 항목을 찾을 수 없습니다.")
            roles = (next(index for index, label in slices.items() if label == roles[0]),)
            updates[key + "matrix_chart_slice"] = roles[0]
        updates[key + "matrix_chart"] = chart_label
    else:
        prefix = key + "raw_" if isinstance(spec, RawSummary) else key
        updates[key + "chart"] = chart_label
        updates.update({prefix + field: name for field, name in zip(("chart_x", "chart_y"), roles)})
    update_summary_chart(restored, chart_label, roles)
    restored["editor_chart"][2]["analysisStyle"] = {
        field: chart[field] for field in ("preset", "labels", "details") if isinstance(chart.get(field), dict)
    }
    state.guided_summary = restored
    remember_analysis_columns(eligible)
    state.update(updates)


def analysis_panel():
    state = st.session_state
    if notice := state.pop("analysis_restore_notice", None):
        st.warning(notice)
    allowed = state.analysis_columns
    scope = state.revision, tuple(allowed)
    summary = state.get("guided_summary")
    renames = state.pop("summary_column_renames", {})
    frame = state.working[allowed]
    key = f"summary_{state.source_version}_"
    if summary is not None and summary["scope"] != scope:
        old_revision, old_columns = summary["scope"]
        state.pop("guided_summary")
        if old_revision != state.revision and tuple(renames.get(name, name) for name in old_columns) == scope[1]:
            summary = refresh_sheet_summary(summary, frame, scope, renames, key)
            if summary is not None:
                state.guided_summary = summary
        else:
            summary = None
    if not allowed:
        st.info("현재 시트에 분석할 열이 없습니다.")
        return None

    table_pane, chart_pane = summary_chart_columns()
    with table_pane:
        requested = summary_controls(frame, key)
        word_mode = state.get(key + "source") == WORD_FREQUENCY
        word_summary = display_word_summary(frame, key) if word_mode else None
        if summary is not None:
            old = summary["spec"]
            if type(old).__name__ in ("ColumnSummarySpec", "SummarySpec") and not hasattr(old, "additional"):
                old = (ColumnSummarySpec(old.aggregation) if type(old).__name__ == "ColumnSummarySpec"
                       else SummarySpec(old.groups, old.aggregation, old.metric))
                summary["spec"] = old
            result_mode = "원본" if isinstance(old, RawSummary) else "열별" if isinstance(old, ColumnSummarySpec) else "그룹별"
            if isinstance(old, MatrixSpec):
                result_mode = old.mode
            if result_mode != state.get(key + "source") or (isinstance(old, MatrixSpec) and old != state.get(key + "matrix_draft")):
                state.pop("guided_summary", None)
                summary = None
        if requested is not None:
            result = summary_result(frame, requested)
            if result.table.empty:
                st.info(result.note)
            else:
                summary = {"scope": scope, "spec": requested, "result": result}
                state.guided_summary = summary
        if summary is not None:
            spec, result = summary["spec"], summary["result"]
            raw = isinstance(spec, RawSummary)
            table = result.table.head(100) if raw else result.table
            if isinstance(spec, MatrixSpec):
                show_copy_table(table, matrix_spec=spec)
            else:
                show_copy_table(table, state.get("date_formats"))
            with st.container(key="analysis-summary-grid"):
                if isinstance(spec, MatrixSpec):
                    show_matrix(table, spec)
                else:
                    show_table(table, date_formats=state.get("date_formats"),
                               column_width=round(100 * 14 / 12), hide_index=True, black_text=True)
            if raw and len(result.table) > 100:
                st.caption("처음 100행을 표시합니다.")

    with chart_pane, st.container(key="analysis-chart-pane"):
        with st.container(key="chart-panel-heading"):
            st.subheader("차트")
        if word_mode:
            if word_summary is None:
                return None
            column, table, _ = word_summary
            chart = draw_word_frequency_chart(word_summary, allowed, key)
            return {"텍스트 열": column, "집계": WORD_FREQUENCY, "요약표 미리보기": table_records(table.head(24)),
                    **({"현재 차트": chart} if chart else {})}
        if summary is None:
            st.info("요약표를 먼저 만들어 주세요.")
            return None
        if isinstance(spec, MatrixSpec):
            chart = draw_summary_chart(summary, result, spec, key)
            preview = result.table.iloc[:24, :24]
            return {"집계": spec.kind, "선택 열": list(spec.columns), "단위": spec.unit if spec.mode == "크로스탭" else "계수",
                    "행 이름": list(map(str, preview.index)), "열 이름": list(map(str, preview.columns)),
                    "요약표 미리보기": preview.astype(object).where(preview.notna(), None).values.tolist(),
                    **({"현재 차트": chart} if chart else {})}
        if not raw and spec.additional:
            measures = list(result.table.columns[len(spec.groups):])
            measure = required_chart_column(st, "차트 지표", measures, key + "chart_measure")
            if measure != summary.get("measure"):
                summary["measure"] = measure
                summary.pop("editor_chart", None)
                summary.pop("chart_editor_view", None)
        full_table = result.table
        spec, result = chart_projection(summary)
        chart = draw_summary_chart(summary, result, spec, key)

    if not raw and summary["spec"].additional:
        displayed = {"계산 항목": list(full_table.columns[len(spec.groups):]), "복수 계산 요약표": table_records(full_table.head(34))}
    else:
        displayed = {}
    if isinstance(spec, ColumnSummarySpec):
        evidence = {"그룹 기준": list(spec.groups), "집계": spec.aggregation,
                    "단위": "유효값 건수" if spec.aggregation == COUNT else "열별 원본 단위",
                    "열별 집계": True,
                    "요약표 전체 행 수": len(result.table),
                    "요약표 미리보기": table_records(result.table.head(24))}
        if chart is not None:
            evidence["현재 차트"] = chart
        return {**evidence, **displayed}
    if raw:
        evidence = {"선택 열": list(spec.columns), "집계": "원본", "원본 전체 행 수": len(result.table),
                    "단위": count_unit(state.raw), "분석 기간": analysis_period(result.table)}
        if chart is not None:
            evidence["현재 차트"] = chart
        return evidence

    selected = list(spec.groups) + ([spec.metric] if spec.metric else [])
    evidence = {
        "그룹 기준": list(spec.groups),
        "단위": count_unit(state.raw) if spec.metric is None else "원본 열 단위",
        "분석 기간": analysis_period(result.table),
    }
    if spec.metric is not None:
        evidence["집계 대상 열"] = spec.metric
    evidence.update(report_evidence(result, selected, None, spec.aggregation, len(frame)))
    evidence.pop("차트")
    measure = result.table.columns[-1]
    evidence["전체 요약표의 상위 3행"] = table_records(result.table.nlargest(3, measure))
    if chart is not None:
        evidence["현재 차트"] = chart
    return {**evidence, **displayed}


def optional_column(container, label, options, key, placeholder="선택 안 함"):
    state = st.session_state
    if state.get(key) is not None and state[key] not in options:
        state[key] = None
    return container.selectbox(label, options, index=None, key=key, placeholder=placeholder)


def analysis_code(summary):
    if summary is None or isinstance(summary["spec"], RawSummary):
        return "그룹 요약표를 먼저 만들어 주세요."
    spec, result = summary["spec"], summary["result"]
    if isinstance(spec, MatrixSpec):
        return ("현재 요약표의 Python 예시\n\n```python\nfrom matrix_summary import MatrixSpec, matrix_summary\n"
                f"table = matrix_summary(df, {spec!r}).table\n```")
    groups = list(spec.groups)
    methods = (spec.aggregation, *spec.additional)
    if isinstance(spec, ColumnSummarySpec):
        columns = list(spec.columns) or result.table["열 이름"].tolist()
        calculation = f"summarize_columns(df[{columns!r}], {methods!r}, {(bool(spec.columns) and spec.include_empty)!r})"
    else:
        calculation = f"summarize_groups(df, {groups!r}, {spec.metric!r}, {methods!r})"
    return ("현재 요약표의 Python 예시\n\n```python\nfrom analysis import " + calculation.split("(")[0]
            + "\ntable = " + calculation + ".table\n```")


def analysis_question(stage, question, settings):
    if stage != "데이터 분석" or re.search(r"어떻게|방법|순서|가이드|how (?:do|can|to)", question, re.I):
        return None
    state = st.session_state
    current = state.get("guided_summary")
    if re.search(r"파이썬|python|코드", question, re.I):
        return analysis_code(current)
    draft = question.rstrip(" .!")
    request = (r"만들어|만들고|생성해|그려|바꿔|바꾸고|변경해|수정해|적용해|해\s*줘|"
               r"(?:만들기|그리기|생성|변경|수정|적용)$|\b(?:create|draw|change|set)\b")
    if question.endswith(("?", "？")) or not re.search(request, draft, re.I):
        return None
    wants_summary = bool(re.search(r"요약표|집계|건수|개수|횟수|합계|평균|중앙값|최빈값|summary", question, re.I))
    wants_chart = bool(re.search(r"차트|그래프|막대|꺾은선|산점도|버블|히트맵|트리맵|파이|원형|선버스트|히스토그램|chart",
                                 question, re.I))
    wants_title = bool(re.search(r"제목|title", question, re.I))
    wants_color = bool(re.search(r"색|파랑|파란|초록|주황|빨강|빨간|#[\da-f]{6}\b|color", question, re.I))
    if not (wants_summary or wants_chart or wants_title or wants_color):
        return None
    if not state.get("source_id"):
        return "적재에서 파일과 시트를 먼저 선택해 주세요."
    allowed = state.analysis_columns
    if not allowed:
        return "현재 시트에 분석할 열이 없습니다."

    frame = state.working[allowed]
    numeric = [name for name in allowed if column_kind(frame[name]) == "숫자"]
    spec = current["spec"] if current else None
    context = {"선택 가능 열": list(allowed), "숫자 열": numeric, "차트 유형": list(CHOICE_BY_LABEL)}
    if isinstance(spec, MatrixSpec):
        context["현재 요약표"] = {"선택 열": list(spec.columns), "집계": spec.kind}
        cells = matrix_cells(current["result"].table, spec)
        context["차트 유형"] = [choice.label for choice in matrix_chart_choices(cells, spec)]
        context["차트 기준 항목"] = {
            chart: list(slices.values()) for chart in context["차트 유형"]
            if (slices := matrix_chart_slices(cells, spec, chart))
        }
    elif spec is not None:
        context["현재 요약표"] = ({"원본 열": list(spec.columns)} if isinstance(spec, RawSummary)
                                 else {"그룹 기준": list(spec.groups), "집계": spec.aggregation, "대상 열": spec.metric})
    if current and "editor_chart" in current:
        context["현재 차트 유형"] = current["editor_chart"][0]
    plan, clarification = workspace_action(settings, question, context)
    if plan is None:
        return clarification

    summary_plan, chart_plan, style_plan = (plan[field] for field in ("summary", "chart", "style"))
    updated = dict(current) if current else None
    widgets = {}
    messages = []
    if summary_plan is not None:
        if not wants_summary or not isinstance(summary_plan, dict) or set(summary_plan) != {"groups", "aggregation", "metric"}:
            raise ValueError("AI가 반환한 요약표 설정을 확인할 수 없습니다.")
        spec = summary_spec(summary_plan["groups"], summary_plan["aggregation"], summary_plan["metric"], allowed, numeric)
        result = summary_result(frame, spec)
        if result.table.empty:
            raise ValueError(result.note)
        updated = {"scope": (state.revision, tuple(allowed)), "spec": spec, "result": result}
        groups = list(spec.groups)
        widgets["methods_그룹별"] = [spec.aggregation]
        widgets.update(source="그룹별", groups=groups, column_means_selected=False,
                       method=spec.aggregation, target=spec.metric,
                       manual_draft=(groups, spec.aggregation, spec.metric))
        messages.append(f"요약표 {len(result.table):,}행을 만들었습니다.")
    if chart_plan is not None:
        if not wants_chart or not isinstance(chart_plan, dict) or set(chart_plan) != {"type", "columns"}:
            raise ValueError("AI가 반환한 차트 설정을 확인할 수 없습니다.")
        if updated is None:
            raise ValueError("차트에 사용할 요약표를 먼저 만들어 주세요.")
        chart, roles = chart_plan["type"], chart_plan["columns"]
        if not isinstance(chart, str) or not isinstance(roles, list) or any(not isinstance(role, str) for role in roles):
            raise ValueError("AI가 반환한 차트 유형이나 축을 확인할 수 없습니다.")
        if isinstance(spec, MatrixSpec):
            slices = matrix_chart_slices(matrix_cells(updated["result"].table, spec), spec, chart)
            indices = [index for index, name in slices.items() if roles == [name]]
            if slices and not roles:
                indices = [next(iter(slices))]
            if slices and len(indices) != 1:
                raise ValueError("차트에 사용할 기준 항목을 지정해 주세요.")
            update_summary_chart(updated, chart, tuple(indices))
            widgets["matrix_chart"] = chart
            if indices:
                widgets["matrix_chart_slice"] = indices[0]
        else:
            if chart == "막대" and not isinstance(spec, RawSummary) and len(spec.groups) == 2:
                chart = "그룹막대"
            update_summary_chart(updated, chart, tuple(roles))
            if isinstance(spec, RawSummary):
                widgets.update(raw_chart_x=roles[0], raw_chart_y=roles[1])
            else:
                widgets.update(chart=chart, chart_x=roles[0] if roles else None, chart_y=roles[1] if len(roles) == 2 else None)
        messages.append(f"{chart} 차트를 그렸습니다.")
    if style_plan is not None:
        if not isinstance(style_plan, dict) or set(style_plan) != {"title", "color"}:
            raise ValueError("AI가 반환한 차트 변경 내용을 확인할 수 없습니다.")
        if updated is None or "editor_chart" not in updated:
            raise ValueError("변경할 차트를 먼저 그려 주세요.")
        title, color = style_plan["title"], style_plan["color"]
        if title is not None and (not wants_title or not isinstance(title, str) or not title.strip() or len(title) > 160):
            raise ValueError("차트 제목을 160자 이내로 알려 주세요.")
        if color is not None and (not wants_color or not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("적용할 색 이름이나 6자리 색상 코드를 알려 주세요.")
        if title is None and color is None:
            raise ValueError("변경할 제목이나 색상을 알려 주세요.")
        style = updated.get("chart_style", {})
        updated["chart_style"] = {"id": style.get("id", 0) + 1, "title": title, "color": color}
        if title is not None:
            messages.append(f"차트 제목을 변경했습니다. “{title}”")
        if color is not None:
            messages.append(f"차트 색상을 {color}로 변경했습니다.")
    if not messages:
        raise ValueError("생성할 요약표나 차트, 또는 변경할 설정을 알려 주세요.")
    state.guided_summary = updated
    key = f"summary_{state.source_version}_"
    state.analysis_widget_updates = {key + name: value for name, value in widgets.items()}
    return " ".join(messages)


def workspace_evidence(stage, eda_overview, analysis):
    state = st.session_state
    evidence = {"작업 단계": stage}
    if not state.get("source_id"):
        return {**evidence, "파일 상태": "파일 미선택"}
    frame = state.working
    evidence.update({
        "파일": state.workbook_id[0], "시트": state.source_id[1],
        "원본 행": len(state.raw), "현재 행": len(frame), "열 수": len(frame.columns),
    })
    if stage == "적재":
        evidence["열 이름"] = list(frame.columns)
    elif stage == "EDA/전처리":
        evidence["선택 열"] = eda_columns()
        active = state.get(f"frequency_{state.source_version}")
        if state.eda and active in evidence["선택 열"]:
            evidence["활성 열"] = active
        if eda_overview is not None:
            evidence["컬럼요약"] = eda_overview.head(24).to_dict("records")
        else:
            evidence["EDA 상태"] = "EDA 실행 전"
    elif analysis is not None:
        evidence.update(analysis)
    else:
        evidence["분석 상태"] = "분석 결과 없음"
    return evidence


def render_workspace():
    state = st.session_state
    state.update(state.pop("analysis_widget_updates", {}))
    intent = state.setdefault("sheet_save_intent", {})
    toolbar = st.container(key="workbook-toolbar")
    left, right = workspace_columns()
    with left, st.container(key="workspace-stage-pane"):
        actions = st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center",
                               gap="small", wrap=False, key="workspace-stage-actions")
        stages = ("적재", "EDA/전처리", "데이터 분석")
        load_tab, preprocess_tab, analysis_tab = st.tabs(stages, key="workflow_stage", on_change="rerun")
        with load_tab:
            preview = st.container(key="sheet-preview")
            with toolbar:
                has_source, upload = workbook_toolbar(load_tab)
            with preview:
                if has_source:
                    current_sheet_preview()
                else:
                    st.info("엑셀 파일을 선택하거나 업로드하세요.")
        with actions:
            if has_source and st.button("EDA 실행", key="eda-run", type="primary", disabled=not eda_columns()):
                state.eda = True
            st.html("""
                <button type="button" class="workspace-pane-toggle" data-pane-toggle="expand" aria-expanded="false"
                        aria-label="인사이트 펼치기" title="인사이트 펼치기"><span aria-hidden="true">‹</span> 인사이트</button>
            """, width="content")
        if has_source:
            restore_saved_analysis()
            with preprocess_tab:
                eda_overview = eda_preprocessing_panel()
            if pending := intent.get("source"):
                if pending != (state.workbook_token, state.source_id):
                    intent.clear()
                elif not state.get("sheet_save_job"):
                    with toolbar:
                        save_current_sheet(upload)
                        if notice := state.pop("saved_notice", None):
                            st.toast(notice)
            with analysis_tab:
                analysis = analysis_panel()
        else:
            intent.clear()
            state.pop("pending_analysis_restore", None)
            st.session_state.pop("calculation_cache", None)
            st.session_state.pop("calculation_revision", None)
            for tab in (preprocess_tab, analysis_tab):
                tab.info("엑셀 파일을 선택하거나 업로드하세요.")
            eda_overview = analysis = None
    stage = st.session_state.get("workflow_stage") or stages[0]
    with right, st.container(key="workspace-insights"):
        st.html("""
            <button type="button" class="workspace-pane-toggle" data-pane-toggle="collapse" aria-expanded="true"
                    aria-label="인사이트 접기" title="인사이트 접기">›</button>
        """)
        insights_tab, = st.tabs(["인사이트"])
        with insights_tab:
            insights_panel(stage, workspace_evidence(stage, eda_overview, analysis), analysis, analysis_question)


if __name__ == "__main__":
    st.set_page_config(page_title="엑셀 데이터 분석", layout="wide")
    with st.container(key="workbook-title"):
        st.header("엑셀 데이터 분석")
    st.html("""
    <style>
        [data-testid="stHeader"], [data-testid="stToolbar"] {
            height: 30px;
            min-height: 30px;
        }
        [data-testid="stHeader"] {
            background: transparent;
        }
        :is([data-testid="stMainBlockContainer"], [data-testid="stSelectboxVirtualDropdown"],
            .st-key-saved-workbook-rows) {
            --page-text-size: 12px;
            font-size: var(--page-text-size);
        }
        [data-testid="stMainBlockContainer"] {
            --page-row-gap: 8px;
            --page-tab-height: 28px;
            --page-header-height: 30px;
            padding-top: 0;
            padding-bottom: 8px;
            padding-inline: 12px;
        }
        [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {
            row-gap: var(--page-row-gap);
        }
        [data-testid="stMainBlockContainer"] [data-testid="stTabs"] [role="tabpanel"] {
            padding-top: var(--page-row-gap);
        }
        [data-testid="stMainBlockContainer"] [data-testid="stTab"] {
            height: var(--page-tab-height);
        }
        .st-key-workflow_stage {
            position: relative;
        }
        .st-key-workflow_stage [data-testid="stTabPanel"][data-st-inactive]:has(.st-key-sheet-preview) {
            /* Keep the preview measurable so its canvas survives tab switches. */
            display: block;
            position: absolute;
            inset-inline: 0;
            height: 0;
            padding-block: 0;
            overflow: clip;
            visibility: hidden;
        }
        .st-key-workflow_stage > div > [role="tablist"] {
            position: sticky;
            top: 0;
            z-index: 5;
            background: var(--st-background-color, white);
        }
        [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"]
            > [data-testid="stLayoutWrapper"]:has(> .st-key-workbook-title) {
            position: sticky;
            top: 0;
            z-index: 6;
            background: var(--st-background-color, white);
        }
        @media (max-width: 900px) {
            .st-key-workflow_stage > div > [role="tablist"] {
                top: calc(var(--page-header-height) + var(--page-row-gap));
            }
        }
        [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] {
            min-height: 18px;
        }
        .st-key-workspace-insights {
            position: relative;
            padding-bottom: 8px;
            padding-inline: 12px;
        }
        .st-key-workspace-insights [data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > [data-pane-toggle="collapse"]) {
            position: absolute;
            inset-block-start: calc((var(--page-tab-height) - 15px) / 2);
            inset-inline-start: 71px;
            width: max-content;
            z-index: 1;
        }
        :is(.st-key-summary-panel-heading, .st-key-chart-panel-heading) {
            margin-block-end: 12px;
        }
        .st-key-preprocessing-toolbar > :is(.st-key-preprocessing-reset, :has(.st-key-preprocessing-reset)) {
            margin-inline-start: auto;
        }
        .st-key-eda-frequency-grid [data-testid="stElementToolbar"] {
            inset-block-start: calc(-1 * var(--page-row-gap));
        }
        @media (min-width: 901px) {
            [data-testid="stMainBlockContainer"] {
                display: flex;
                flex-direction: column;
                height: 100dvh;
            }
            [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"],
            [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > :has(> .st-key-analysis-workspace),
            .st-key-analysis-workspace,
            .st-key-analysis-workspace > [data-testid="stLayoutWrapper"],
            .st-key-analysis-workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                flex: 1;
                min-height: 0;
            }
            .st-key-analysis-workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                grid-template-rows: minmax(0, 1fr);
            }
            .st-key-analysis-workspace
                [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="work"])
                > [data-testid="stColumn"]:not(:nth-child(2)) {
                align-self: stretch;
                min-height: 0;
                max-height: none;
            }
            .st-key-analysis-workspace [data-testid="stColumn"]:has(.st-key-workflow_stage) {
                scroll-padding-top: var(--page-tab-height);
            }
            .workspace-split-grip[data-split="work"] {
                top: var(--page-tab-height);
            }
        }
        :is([data-testid="stMainBlockContainer"], .st-key-saved-workbook-rows)
            :is(p, li, label, button, input, textarea, pre, code, dt, dd,
                [data-testid="stMarkdownContainer"], [data-testid="stText"] span),
        [data-testid="stSelectboxVirtualDropdown"] [role="option"],
        [data-testid="stSelectboxVirtualDropdown"] [role="option"] :is(div, span) {
            font-size: var(--page-text-size);
        }
        [data-testid="stMainBlockContainer"] h3 {
            font-size: 13px;
            padding-block: 6px 4px;
        }
        [data-testid="stMainBlockContainer"] :is(p, li, [data-testid="stText"] span) {
            line-height: 1.4;
        }
        .st-key-workbook-title h2 {
            display: flex;
            align-items: center;
            min-height: var(--page-header-height);
            font-size: 16px;
            padding-block: 0;
        }
        .st-key-workbook-toolbar {
            container-type: inline-size;
        }
        .st-key-workbook-toolbar [data-testid="stHorizontalBlock"] {
            display: grid;
            grid-template-columns: max-content minmax(0, 388px) 28px repeat(3, max-content)
                                   clamp(180px, 20vw, 320px) max-content 116px;
            justify-content: start;
            align-items: center;
            gap: 6px;
        }
        @container (max-width: 710px) {
            .st-key-workbook-toolbar [data-testid="stHorizontalBlock"] {
                grid-template-columns: max-content minmax(0, 1fr) minmax(0, 1fr) max-content minmax(66px, .75fr) 28px;
            }
            .st-key-workbook-toolbar [data-testid="stColumn"]:nth-child(2) { grid-column: span 4; }
            .st-key-workbook-toolbar [data-testid="stColumn"]:nth-child(4) { grid-column: span 2; }
            .st-key-workbook-toolbar [data-testid="stColumn"]:nth-child(6) { grid-column: span 3; }
            .st-key-workbook-toolbar [data-testid="stColumn"]:nth-child(7) { grid-column: span 3; }
            .st-key-workbook-toolbar [data-testid="stColumn"]:nth-child(9) { grid-column: span 2; }
        }
        .st-key-workbook-toolbar .workbook-field-label {
            display: block;
            font-size: var(--page-text-size);
            line-height: var(--control-height);
            white-space: nowrap;
        }
        .st-key-workbook-toolbar [data-testid="stColumn"] {
            width: 100%;
            min-width: 0;
        }
        .st-key-chart-role-row [data-testid="stSelectbox"] {
            display: grid;
            grid-template-columns: 70px minmax(0, 1fr);
            gap: 8px;
            align-items: center;
        }
        .st-key-word-chart-limit [data-testid="stNumberInput"] {
            display: grid;
            grid-template-columns: max-content minmax(0, 1fr);
            gap: 8px;
            align-items: center;
        }
        .st-key-word-chart-limit [data-testid^="stNumberInputStep"] {
            display: none;
        }
        .st-key-word-chart-limit input[type="number"] {
            appearance: textfield;
        }
        .st-key-word-chart-limit input[type="number"]::-webkit-inner-spin-button,
        .st-key-word-chart-limit input[type="number"]::-webkit-outer-spin-button {
            appearance: none;
            margin: 0;
        }
        :is(.st-key-summary-controls, .st-key-chart-role-row) [data-testid="stWidgetLabel"] {
            margin: 0;
        }
        :is([data-testid="stMainBlockContainer"], [data-testid="stDialog"], [data-testid="stPopoverBody"]) {
            --control-height: 28px;
            --control-inner-height: 26px;
        }
        :is([data-testid="stMainBlockContainer"], [data-testid="stDialog"], [data-testid="stPopoverBody"])
            :is(button[data-testid^="stBaseButton-"], button[data-testid="stPopoverButton"],
                [role="dialog"] > button[aria-label="Close"]) {
            height: var(--control-height);
            min-height: var(--control-height);
            padding-block: 0;
            border-radius: 0;
        }
        :is([data-testid="stMainBlockContainer"], [data-testid="stDialog"], [data-testid="stPopoverBody"])
            :is([data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"],
                [data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"],
                textarea, [data-testid="stExpander"] details, [data-testid="stAlert"], [role="dialog"]) {
            border-radius: 0;
        }
        :is([data-testid="stMainBlockContainer"], [data-testid="stDialog"], [data-testid="stPopoverBody"])
            [data-testid="stBaseButton-primary"] {
            background-color: #0059e6;
            border-color: #0059e6;
            color: white;
        }
        [data-testid="stMainBlockContainer"] [data-testid="stTab"][aria-selected="true"] {
            color: #0059e6;
        }
        [data-testid="stMainBlockContainer"] [data-baseweb="tab-highlight"] {
            background-color: #0059e6;
        }
        [data-testid="stMultiSelectTagsContainer"] [role="group"] > span {
            border-radius: 0;
        }
        [data-testid="stMultiSelect"]:not(:has(input:disabled))
            [data-testid="stMultiSelectTagsContainer"] [role="group"] > span,
        .st-key-summary-available-columns [data-testid="stMultiSelectTagsContainer"] [role="group"] > span {
            background: #0059e6;
            color: white;
        }
        .st-key-chart-role-row [data-testid="stWidgetLabel"] p {
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }
        :is(.st-key-sheet-preview, .st-key-workbook-toolbar, .st-key-analysis-chart-pane) [data-stale="true"] {
            opacity: 1;
        }
        .st-key-chart-actions [data-testid="stButton"] button {
            white-space: nowrap;
        }
        .st-key-chart-role-row [data-testid="stHorizontalBlock"] {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
        }
        .st-key-chart-role-row [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 144px;
            min-width: min(100%, 144px);
            width: auto;
        }
        .st-key-chart-role-row [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
            flex: 0 0 max-content;
            min-width: 0;
            max-width: 100%;
        }
        .st-key-chart-actions [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap;
        }
        .st-key-summary-panel-heading [data-testid="stHorizontalBlock"] {
            display: grid;
            grid-template-columns: 60px minmax(0, 1fr);
            gap: 8px;
            align-items: center;
        }
        .st-key-summary-panel-heading [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            width: 100%;
            min-width: 0;
        }
        .st-key-summary-controls {
            container: summary-controls / inline-size;
            --summary-label-width: 56px;
        }
        .st-key-summary-controls :is(.st-key-matrix-fields, .st-key-cross-fields,
            .st-key-summary-setup-row [data-testid="stHorizontalBlock"]) {
            display: grid;
            grid-template-columns: repeat(var(--summary-field-count, 3), minmax(0, 1fr));
            gap: 8px;
            align-items: center;
        }
        @container summary-controls (max-width: 530px) {
            .st-key-summary-controls :is(.st-key-matrix-fields, .st-key-cross-fields,
                .st-key-summary-setup-row [data-testid="stHorizontalBlock"]) {
                --summary-field-count: 2;
            }
        }
        @container summary-controls (max-width: 330px) {
            .st-key-summary-controls :is(.st-key-matrix-fields, .st-key-cross-fields,
                .st-key-summary-setup-row [data-testid="stHorizontalBlock"]) {
                --summary-field-count: 1;
            }
        }
        .st-key-summary-controls :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"]) {
            display: grid;
            grid-template-columns: var(--summary-label-width) minmax(0, 1fr);
            align-items: center;
            gap: 6px;
            width: 100%;
        }
        .st-key-summary-setup-row [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            width: 100%;
            min-width: 0;
        }
        .st-key-summary-setup-row [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
            justify-self: end;
            width: max-content;
            max-width: 100%;
        }
        .st-key-summary-controls [data-testid="stMultiSelect"] [role="group"]:has(> [data-testid="stMultiSelectTagsContainer"]) {
            height: var(--control-height);
        }
        :is(.st-key-summary-available-columns, .st-key-summary-scope-row, .st-key-summary-setup-row) {
            --summary-active-border: #536780; /* Inset stroke keeps existing control dimensions. */
        }
        :is(.st-key-summary-scope-row, .st-key-summary-setup-row)
            :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"])
            [role="group"]:has(input:enabled) {
            box-shadow: inset 0 0 0 1px var(--summary-active-border);
        }
        :is(.st-key-summary-scope-row, .st-key-summary-setup-row)
            :is([data-testid="stSelectbox"], [data-testid="stMultiSelect"])
            [role="group"]:has(input:enabled):not(:focus-within) {
            border-color: var(--summary-active-border);
        }
        .st-key-summary-setup-row button[data-testid="stBaseButton-primary"]:enabled {
            border-color: #173e79;
            box-shadow: inset 0 0 0 1px #173e79;
        }
        .st-key-summary-setup-row [data-testid="stBaseButton-primary"] {
            white-space: nowrap;
        }
        .st-key-analysis-workspace button.workspace-pane-toggle {
            height: 15px;
            min-height: 15px;
            padding: 0;
            line-height: 1;
            font-size: 12px;
        }
        .st-key-analysis-workspace .workspace-pane-toggle[data-pane-toggle="expand"] {
            height: var(--control-height);
            min-height: var(--control-height);
            padding-inline: 8px;
            border-radius: 0;
        }
        [data-testid="stMainBlockContainer"] .st-key-workspace-stage-pane {
            row-gap: 0;
        }
        .st-key-workspace-stage-pane > :has(> .st-key-workspace-stage-actions) {
            position: sticky;
            top: 0;
            height: 0;
            z-index: 6;
        }
        .st-key-workspace-stage-actions {
            position: absolute;
            inset: 0 0 auto;
            min-height: var(--page-tab-height);
            column-gap: var(--page-row-gap);
            pointer-events: none;
        }
        .st-key-workspace-stage-actions button {
            pointer-events: auto;
        }
        .st-key-workspace-stage-pane .st-key-workflow_stage > div > [role="tablist"] {
            padding-inline-end: calc(var(--insights-button-space, 0px) + var(--eda-button-space, 0px));
        }
        [data-pane-collapsed] .st-key-workspace-stage-pane {
            --insights-button-space: 80px;
        }
        .st-key-workspace-stage-pane:has(.st-key-eda-run):has(
            .st-key-workflow_stage > div > [role="tablist"] > [role="tab"]:nth-of-type(2)[aria-selected="true"]
        ) {
            --eda-button-space: 79px;
        }
        .st-key-workspace-stage-pane:not(:has(
            .st-key-workflow_stage > div > [role="tablist"] > [role="tab"]:nth-of-type(2)[aria-selected="true"]
        )) .st-key-eda-run {
            display: none;
        }
        .st-key-analysis-workspace [data-testid="stHorizontalBlock"]:not([data-pane-collapsed])
            > [data-testid="stColumn"] .st-key-workspace-stage-actions
            [data-testid="stElementContainer"]:has([data-pane-toggle="expand"]) {
            display: none;
        }
        @media (max-width: 900px) {
            .st-key-workspace-stage-pane > :has(> .st-key-workspace-stage-actions) {
                top: calc(var(--page-header-height) + var(--page-row-gap));
            }
        }
        @media (max-width: 350px) {
            [data-pane-collapsed] .st-key-workspace-stage-pane:has(.st-key-eda-run):has(
                .st-key-workflow_stage > div > [role="tablist"] > [role="tab"]:nth-of-type(2)[aria-selected="true"]
            ) {
                --insights-button-space: 0px;
                --eda-button-space: 0px;
            }
            [data-pane-collapsed] .st-key-workspace-stage-pane:has(.st-key-eda-run):has(
                .st-key-workflow_stage > div > [role="tablist"] > [role="tab"]:nth-of-type(2)[aria-selected="true"]
            ) > :has(> .st-key-workspace-stage-actions) {
                position: relative;
                top: auto;
                height: var(--control-height);
            }
        }
        :is([data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"],
            [data-testid="stSelectbox"] [role="group"]) {
            height: var(--control-height);
            min-height: var(--control-height);
        }
        :is([data-testid="stTextInput"] input, [data-testid="stSelectbox"] input,
            [data-testid="stNumberInputField"]) {
            padding-block: 0;
        }
        :is([data-testid="stTextInputRootElement"] :is(input, button),
            [data-testid="stNumberInputField"], [data-testid^="stNumberInputStep"],
            [data-testid="stSelectbox"] [role="group"] > :is(input, button),
            [data-testid="stMultiSelect"] [role="group"] > button) {
            height: var(--control-inner-height);
            min-height: var(--control-inner-height);
        }
        :is([data-testid="stRadioOption"], [data-testid="stCheckbox"] label, [data-testid="stToggle"] label) {
            min-height: var(--control-height);
            align-items: center;
        }
        :is(.st-key-sheet-preview-grid, .st-key-eda-overview-grid,
            .st-key-eda-frequency-grid, .st-key-eda-word-grid, .st-key-analysis-summary-grid,
            .st-key-insights-reference-grid) {
            /* The canvas grid draws its built-in text at 14px. */
            zoom: calc(12 / 14);
            --control-height: 35px;
        }
        .st-key-eda-results {
            position: relative;
        }
        .st-key-eda_result_tab > div > [role="tablist"] > [role="tab"]:nth-of-type(2) {
            anchor-name: --eda-word-tab;
        }
        .st-key-eda-results > :has(> .st-key-eda-overview-toolbar) {
            position: absolute;
            top: 0;
            left: calc(110px + var(--page-row-gap));
            left: calc(anchor(--eda-word-tab right) + var(--page-row-gap));
            width: max-content;
            z-index: 1;
        }
        .st-key-eda-results:not(:has(
            .st-key-eda_result_tab > div > [role="tablist"] > [role="tab"]:first-of-type[aria-selected="true"]
        )) > :has(> .st-key-eda-overview-toolbar) {
            display: none;
        }
        .st-key-eda-overview-grid { position: relative; }
        .st-key-eda-overview-grid .st-key-eda-rename-action {
            position: absolute; inset-block-start: 2px; inset-inline-start: 80px;
            width: max-content; z-index: 1;
        }
        .st-key-eda-overview-grid .st-key-eda-rename-action button {
            height: 30px; min-height: 30px;
        }
        :is(.st-key-sheet-preview-grid, .st-key-eda-overview-grid,
            .st-key-eda-frequency-grid) [data-testid="stDataFrame"] {
            width: 100%;
        }
        :is(.st-key-sheet-preview-grid, .st-key-eda-overview-grid,
            .st-key-eda-frequency-grid) [data-testid="stDataFrameResizable"] {
            width: 100% !important;
            max-width: 100% !important;
        }
        @media (max-width: 720px) {
            .st-key-sheet-preview-grid :is([data-testid="stElementContainer"],
                [data-testid="stFullScreenFrame"], [data-testid="stDataFrame"],
                [data-testid="stDataFrameResizable"]) {max-height: 560px !important;}
        }
        [data-testid="stMultiSelect"] [role="group"]:has(> [data-testid="stMultiSelectTagsContainer"]) {
            min-height: var(--control-height);
        }
        [data-testid="stMultiSelectTagsContainer"] {
            padding-block: 2px;
            row-gap: 4px;
        }
        [data-testid="stMultiSelectTagsContainer"] :is([role="group"] > span, input) {
            height: 22px;
            min-height: 22px;
            margin-block: 0;
        }
        [data-testid="stMultiSelectTagsContainer"] input {
            min-width: 12px;
            padding-inline: 2px;
        }
        :is(.st-key-eda-analysis-columns, .st-key-summary-chart-layout, .st-key-summary-available-columns)
            [data-testid="stMultiSelectTagsContainer"] [role="group"] > span {
            font-size: 12px;
        }
        :is(.st-key-eda-analysis-columns, .st-key-summary-chart-layout, .st-key-summary-available-columns)
            [data-testid="stMultiSelectTagsContainer"] [role="group"] > span > span {
            font-size: inherit;
        }
        .st-key-eda-analysis-columns [data-testid="stMultiSelectTagsContainer"] button {
            align-self: stretch;
            display: inline-flex;
            align-items: center;
        }
        .workbook-upload-button {
            height: var(--control-height);
            padding: 0 12px;
            border: 1px solid var(--st-border-color, #ddd7d3);
            border-radius: 0;
            background: var(--st-background-color, white);
            color: inherit;
            font: inherit;
            white-space: nowrap;
            cursor: pointer;
        }
        .workbook-upload-button:hover,
        .workbook-upload-button:focus-visible {
            border-color: #0059e6;
            color: #0059e6;
        }
        /* Keep Streamlit's upload and validation state available to the toolbar. */
        [data-testid="stLayoutWrapper"]:has(> .st-key-excel-uploader):not(
            :has([data-testid="stFileChipIconError"], [data-testid="stFileChipIconSpinner"])
        ),
        .st-key-excel-uploader [data-testid="stFileChip"]:not(
            :has([data-testid="stFileChipIconError"], [data-testid="stFileChipIconSpinner"])
        ),
        .st-key-excel-uploader button[aria-label="Add files"] {
            display: none;
        }
        .st-key-excel-uploader [data-testid="stFileUploaderDropzone"] {
            padding: 0;
            border: 0;
            background: transparent;
        }
    </style>
    <script>
        if (!document.documentElement.hasAttribute('data-workbook-picker')) {
            document.documentElement.setAttribute('data-workbook-picker', '');
            document.addEventListener('click', event => {
                const button = event.target.closest?.('.workbook-upload-button');
                button?.closest('.st-key-workbook-toolbar')
                    ?.querySelector('.st-key-excel-uploader input[type="file"]')?.click();
            });
        }
        for (const [guard, selector, action, allowEmpty] of [
            ['data-insights-question-enter', '.st-key-workspace-insights textarea[aria-label="AI에게 질문"]', '질문 보내기', false],
        ]) {
            if (document.documentElement.hasAttribute(guard)) continue;
            document.documentElement.setAttribute(guard, '');
            document.addEventListener('keydown', event => {
                if (event.key !== 'Enter' || event.shiftKey || event.ctrlKey || event.metaKey ||
                    event.altKey || event.isComposing || event.keyCode === 229) return;
                const input = event.target;
                if (!input.matches?.(selector)) return;
                const form = input.closest('[data-testid="stForm"]');
                const send = Array.from(form?.querySelectorAll('button') ?? [])
                    .find(button => button.textContent.trim() === action);
                if (!send || send.disabled) return;
                event.preventDefault();
                if (event.repeat || (!allowEmpty && !input.value.trim())) return;
                // Blurring commits the draft to Streamlit's form before submission.
                input.blur();
                send.click();
            }, true);
        }
    </script>
    """, unsafe_allow_javascript=True)
    render_workspace()
