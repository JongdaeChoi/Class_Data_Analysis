import hashlib
import html
import json
import re
import sqlite3
from datetime import UTC, datetime

import streamlit as st

from report_generation import explain_analysis, recent_messages, select_analysis_findings
from insight_history import (
    MAX_CONVERSATION_TITLE, delete_conversation, get_prompt, list_analysis_results, list_conversations,
    read_turns, save_analysis_result, save_conversation, save_prompt,
)
from insight_settings import ai_settings_controls
from insights import (ANALYSIS_EXPLANATION, SHEET_EXPLANATION, analysis_explanation_evidence, previous_turn_evidence,
                      sheet_explanation_evidence, table_records)
from report_providers import REPORT_INSTRUCTIONS

EXPLANATION_QUESTIONS = {
    SHEET_EXPLANATION: "현재 전처리된 시트 전체의 규모, 데이터 품질과 주요 분포를 해석해 주세요.",
    ANALYSIS_EXPLANATION: "현재 표·차트에서 놓치기 쉬운 중요한 수치 비교를 선택해 주세요.",
}

REPORT_PANEL_STYLE = """
<style>
    [data-testid="stChatMessage"]:has([class*="st-key-insight-chart-question-"]) {
        align-items: center;
        gap: 8px;
        padding: 6px 12px;
    }
    [data-testid="stChatMessage"]:has([class*="st-key-insight-chart-question-"])
        [data-testid="stChatMessageAvatarUser"] {
        width: 22px;
        height: 22px;
        flex: 0 0 22px;
        border-radius: 6px;
    }
    [data-testid="stChatMessage"]:has([class*="st-key-insight-chart-question-"])
        [data-testid="stChatMessageAvatarUser"] svg {
        width: 14px;
        height: 14px;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] {
        min-width: 0;
        font-size: 13.5px;
        line-height: 1.5;
        overflow-wrap: anywhere;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"]
        :is(p, li, th, td) {
        font-size: 13.5px;
        line-height: 1.5;
        white-space: normal;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] :is(h1, h2, h3) {
        font-size: 14px;
        line-height: 1.5;
        padding: 0;
        margin: 0 0 6px;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] :is(h1, h2, h3):first-child {
        font-size: 16px;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] table {
        width: 100%;
        min-width: 0;
        border-collapse: collapse;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] :is(th, td) {
        border: 0;
        border-bottom: 1px solid rgba(128, 128, 128, .25);
        padding: 5px 6px;
        background: transparent;
        overflow-wrap: anywhere;
    }
    [class*="st-key-insight-report-"] [data-testid="stMarkdownContainer"] :is(th, td)[align="right"] {
        text-align: right;
    }
    [class*="st-key-insight-report-"] [data-testid="stCaptionContainer"] p {
        color: #737373;
        font-size: 11px;
    }
</style>
"""


def report_markdown(answer):
    # Some older responses fenced the entire report as Markdown.
    fenced = re.fullmatch(r"```(?:markdown|md)[ \t]*\n([\s\S]*?)\n```[ \t]*", answer.strip(), re.IGNORECASE)
    lines = (fenced[1] if fenced else answer).splitlines()
    fence = None
    for index, line in enumerate(lines):
        if marker := re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line):
            token, rest = marker.groups()
            if fence is None:
                fence = token
            elif token.startswith(fence) and not rest.strip():
                fence = None
            continue
        if fence is not None or not index or "|" not in line or not lines[index - 1].strip():
            continue
        separators = report_table_cells(line)
        if not separators or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in separators):
            continue
        if len(report_table_cells(lines[index - 1])) != len(separators):
            continue
        rows = []
        for data_line in lines[index + 1:]:
            cells = report_table_cells(data_line)
            if len(cells) != len(separators):
                break
            rows.append(cells)
        for col, values in enumerate(zip(*rows)):
            if separators[col].startswith(":"):
                continue
            populated = [value for value in values if value not in {"", "-", "–", "—", "N/A"}]
            if populated and all(re.fullmatch(r"[+−-]?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|건|행|명|개|원|시))?", value)
                                 for value in populated):
                separators[col] = "---:"
        lines[index] = "| " + " | ".join(separators) + " |"
    return "\n".join(lines)


def report_table_cells(line):
    text = line.strip()
    if "|" not in text:
        return []
    cells = re.split(r"(?<!\\)\|", text)
    if cells[0] == "":
        cells.pop(0)
    if cells and cells[-1] == "":
        cells.pop()
    return [cell.strip() for cell in cells]


def render_report_answer(answer):
    prefix = "현재 요약표의 Python 예시\n\n`````python\n"
    suffix = "\n`````"
    if answer.startswith(prefix) and answer.endswith(suffix):
        st.markdown("현재 요약표의 Python 예시")
        st.code(answer.removeprefix(prefix).removesuffix(suffix), language="python")
    else:
        st.markdown(report_markdown(answer))


def insight_text(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = f"{value:,}"
    text = html.escape(str(value), quote=False).replace("\n", " ")
    return re.sub(r"([\\|`*_\[\]~$])", r"\\\1", text)


def findings_report(findings, scope):
    """Build the saved answer and the visuals from the same verified rows."""
    blocks = []
    table_budget = 4
    for item in findings:
        claim = "**" + insight_text(item["claim"]) + "**"
        rows, columns = item["rows"], item["columns"]
        visual = item["visual"]
        table = ""
        if rows and columns and visual != "text":
            if visual == "table" and len(rows) > table_budget:
                visual = "text"
            else:
                if visual == "table":
                    table_budget -= len(rows)
                lines = ["| " + " | ".join(map(insight_text, columns)) + " |"]
                cells = zip(*rows)
                lines.append("| " + " | ".join("---:" if all(isinstance(v, (int, float)) for v in col)
                                                else "---" for col in cells) + " |")
                lines.extend("| " + " | ".join(map(insight_text, row)) + " |" for row in rows)
                table = "\n".join(lines)
        blocks.append((claim, visual, table, item))
    if not blocks:
        blocks.append(("현재 요약표에서 뚜렷한 수치 비교를 확인하기 어렵습니다.", "text", "", {}))
    if scope:
        blocks.append(("확인 범위 · " + insight_text(scope), "text", "", {}))
    answer = "\n\n".join(part for claim, _, table, _ in blocks for part in (claim, table) if part)
    return answer, blocks


def render_findings(blocks, key):
    for index, (claim, visual, table, item) in enumerate(blocks):
        st.markdown(claim)
        if visual in ("line", "bar") and table:
            dimension, measure = item["columns"]
            data = [{"group": row[0], "value": row[1]} for row in item["rows"]]
            category = {"field": "group", "type": "ordinal", "sort": None, "title": dimension}
            amount = {"field": "value", "type": "quantitative", "title": item["unit"] or measure}
            axes = {"x": category, "y": amount} if visual == "line" else {"x": amount, "y": category}
            st.vega_lite_chart(spec={
                "data": {"values": data}, "height": 110, "encoding": axes,
                "mark": {"type": "line", "point": True} if visual == "line" else "bar",
            }, width="stretch", key=f"{key}-viz-{index}")
        elif table:
            st.markdown(table)


def render_saved_report(turn, key):
    if turn["question"] == ANALYSIS_EXPLANATION:
        evidence = json.loads(turn["evidence"])
        if "보고서 선택" in evidence:
            candidates = {item["id"]: item for item in evidence["발견 후보"]}
            chosen = [candidates[id_] for id_ in evidence["보고서 선택"]]
            _, blocks = findings_report(chosen, evidence.get("확인 범위"))
            render_findings(blocks, key)
            return
    render_report_answer(turn["answer"])


def prompt_controls(saved_prompt):
    state = st.session_state
    revision = state.get("insights_prompt_revision", 0)
    key = f"insights_prompt_draft_{revision}"
    with st.form(f"insights_prompt_settings_{revision}"):
        draft = st.text_area("보고서 작성 지침", value=saved_prompt if key not in state else None,
                             key=key, height=150, max_chars=4000)
        save_column, restore_column = st.columns(2)
        save = save_column.form_submit_button("프롬프트 저장")
        restore = restore_column.form_submit_button("기본값 복원")
    if save or restore:
        next_prompt = REPORT_INSTRUCTIONS if restore else draft.strip()
        if not next_prompt:
            st.warning("프롬프트를 입력해 주세요.")
            return saved_prompt
        save_prompt(next_prompt)
        if restore:
            state.insights_prompt_revision = revision + 1
            state.insights_notice = "기본 프롬프트로 복원했습니다."
            st.rerun()
        st.toast("프롬프트를 저장했습니다.")
        return next_prompt
    return saved_prompt


def close_delete_menu(key):
    st.session_state[key] = False


def remove_history(scope, conversation_id, selection_key, popover_key):
    state = st.session_state
    close_delete_menu(popover_key)
    try:
        delete_conversation(scope, conversation_id)
    except sqlite3.Error:
        state.insights_notice = "대화 기록을 삭제할 수 없습니다. 다시 시도해 주세요."
    else:
        state.get(f"{selection_key}_drafts", {}).pop(conversation_id, None)
        state[selection_key] = None
        state.insights_notice = "대화 기록을 삭제했습니다."


def history_selection(selection_key, conversations):
    state = st.session_state
    labels = {}
    for row in conversations:
        stamp = datetime.fromisoformat(row["updated_at"]).replace(tzinfo=UTC).astimezone().strftime("%m-%d %H:%M")
        labels[row["id"]] = f"{row['title']} · {stamp} ({row['id']})"
    if state.get(selection_key) not in labels:
        state[selection_key] = None
    return st.selectbox(
        "대화 기록", list(labels), index=None, key=selection_key, format_func=labels.get,
        placeholder="새 대화", disabled=not labels,
    )


def store_conversation(scope, selection_key, conversation_id, drafts, title_key, save_key):
    state = st.session_state
    expected, pending = drafts.get(conversation_id, (0, []))
    try:
        saved_id = save_conversation(scope, conversation_id, state[title_key], pending, expected_turns=expected)
    except ValueError as error:
        state[f"{save_key}_error"] = str(error)
    except sqlite3.Error:
        state[f"{save_key}_error"] = "대화를 저장할 수 없습니다. 다시 시도해 주세요."
    else:
        drafts.pop(conversation_id, None)
        state[save_key] = False
        state.insights_pending_selection = (selection_key, saved_id)
        state.insights_notice = "대화를 저장했습니다."


def clear_current_conversation(selection_key, conversation_id):
    state = st.session_state
    state[f"{selection_key}_drafts"].pop(conversation_id, None)
    state[selection_key] = None


def history_controls(scope, selection_key, conversation_id, title, drafts, turns):
    state = st.session_state
    pending = drafts.get(conversation_id, (0, []))[1]
    if pending:
        st.caption("미저장 대화 · 저장을 눌러 목록에 추가하세요."
                   if conversation_id is None else "미저장 변경 있음 · 저장을 눌러 반영하세요.")
    elif conversation_id is not None:
        st.caption("저장됨")

    with st.container(horizontal=True, gap="small"):
        st.button("작성 중 대화" if None in drafts and conversation_id is not None else "새 대화",
                  disabled=conversation_id is None, on_click=state.update, args=({selection_key: None},))
        save_key = f"{selection_key}_save_{conversation_id}"
        save_menu = st.popover("저장", key=save_key, on_change="rerun", disabled=not turns)
        if save_menu.open and turns:
            with save_menu, st.form(f"{save_key}_form", border=False):
                title_key = f"{save_key}_title"
                default = title or (turns[0]["question"] or "새 대화").splitlines()[0][:40]
                st.text_input("대화 제목", value=default, max_chars=MAX_CONVERSATION_TITLE, key=title_key)
                if error := state.pop(f"{save_key}_error", None):
                    st.error(error)
                st.form_submit_button(
                    "저장" if conversation_id is None else "다시 저장", type="primary", on_click=store_conversation,
                    args=(scope, selection_key, conversation_id, drafts, title_key, save_key),
                )
        history_delete(scope, selection_key, conversation_id)


def history_delete(scope, selection_key, conversation_id):
    popover_key = f"{selection_key}_delete"
    with st.popover("기록 삭제", key=popover_key, on_change="rerun", disabled=conversation_id is None):
        if conversation_id is not None:
            st.write("선택한 대화의 보고서와 질문·답변을 지울까요?")
            cancel, confirm = st.columns(2)
            cancel.button("취소", on_click=close_delete_menu, args=(popover_key,))
            confirm.button("삭제", type="primary", on_click=remove_history,
                           args=(scope, conversation_id, selection_key, popover_key))


def insights_panel(stage, evidence, analysis, handle_action):
    state = st.session_state
    has_source = bool(state.get("source_id"))
    filename, digest = state.workbook_id if has_source else ("", "")
    sheet_name = state.source_id[1] if has_source else ""
    scope = json.dumps([filename, digest, sheet_name], ensure_ascii=False)
    selection_key = "insights_history_" + hashlib.sha256(scope.encode()).hexdigest()
    if pending := state.pop("insights_pending_selection", None):
        if pending[0] == selection_key:
            state[selection_key] = pending[1]
    if notice := state.pop("insights_notice", None):
        st.toast(notice)

    try:
        saved_prompt = get_prompt(REPORT_INSTRUCTIONS)
        conversations = list_conversations(scope)
    except sqlite3.Error:
        st.error("대화 기록을 불러올 수 없습니다. 앱 폴더의 저장 권한을 확인해 주세요.")
        return

    # Eager tabs keep the question form mounted when switching views.
    chat_tab, settings_tab = st.tabs(["대화", "설정"])
    with settings_tab:
        provider, model, effort, api_key = ai_settings_controls()
        use_openai = provider == "OpenAI API"

        prompt_tab, reference_tab = st.tabs(["프롬프트 설정", "참조 정보"])
        with prompt_tab:
            try:
                saved_prompt = prompt_controls(saved_prompt)
            except sqlite3.Error:
                st.error("프롬프트를 저장할 수 없습니다. 다시 시도해 주세요.")
        with reference_tab:
            reference_info(evidence)

    with chat_tab:
        try:
            conversation_id = history_selection(selection_key, conversations)
            title = next((row["title"] for row in conversations if row["id"] == conversation_id), None)
            drafts = state.setdefault(f"{selection_key}_drafts", {})
            stored_turns = read_turns(scope, conversation_id)
            base_count, pending = drafts.get(conversation_id, (len(stored_turns), []))
            turns = [*stored_turns, *pending]
            history_controls(scope, selection_key, conversation_id, title, drafts, turns)
        except sqlite3.Error:
            st.error("대화 내용을 불러올 수 없습니다. 다시 시도해 주세요.")
            return

    current_id = None
    if has_source and stage == "데이터 분석" and analysis is not None:
        try:
            current_id = save_analysis_result(scope, analysis)
        except (ValueError, sqlite3.Error):
            pass

    history = recent_messages(turns, openai=use_openai)
    with chat_tab:
        st.html(REPORT_PANEL_STYLE)
        if use_openai:
            st.caption("질문과 현재 단계의 요약을 OpenAI로 보냅니다. 후속 질문에는 이전 대화가 포함됩니다.")

        for index, turn in enumerate(turns):
            if turn["question"]:
                with st.chat_message("user"):
                    if turn["question"] == ANALYSIS_EXPLANATION:
                        with st.container(key=f"insight-chart-question-{index}"):
                            st.text(turn["question"])
                    else:
                        st.text(turn["question"])
            with st.chat_message("assistant"):
                with st.container(key=f"insight-report-{index}"):
                    render_saved_report(turn, f"insight-report-{index}")
                    st.caption(f"{turn['provider']} · {turn['model']}")

        disabled = use_openai and not api_key
        sheet_report = chart_report = False
        if has_source:
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center",
                              gap="small"):
                with st.container(horizontal=True, gap="small", width="content"):
                    sheet_report = st.button(SHEET_EXPLANATION, disabled=disabled)
                    chart_report = st.button(ANALYSIS_EXPLANATION, disabled=disabled or analysis is None)
                st.button("대화지우기", disabled=not turns, on_click=clear_current_conversation,
                          args=(selection_key, conversation_id))
        draft_id = f"{selection_key}_{conversation_id}_{turns[-1]['id']}" if turns else selection_key
        with st.form(f"insights_followup_{draft_id}", border=False):
            question = st.text_area("AI에게 질문", key=f"insights_question_{draft_id}",
                                    height=80, max_chars=1000).strip()
            ask = st.form_submit_button("질문 보내기", type="primary", disabled=disabled)
        if not (ask or sheet_report or chart_report):
            return
        if ask and not question:
            st.warning("질문을 입력해 주세요.")
            return
        if sheet_report or chart_report:
            question = SHEET_EXPLANATION if sheet_report else ANALYSIS_EXPLANATION
            request_question = EXPLANATION_QUESTIONS[question]
            history = []
        else:
            request_question = question

        preview = st.empty()
        try:
            if sheet_report:
                request_evidence = sheet_explanation_evidence(state.working, raw_rows=len(state.raw))
            elif chart_report:
                request_evidence = analysis_explanation_evidence(analysis, state.guided_summary["result"].table)
            else:
                request_evidence = question_evidence(stage, evidence, question, scope, current_id, turns)
            settings = provider, model, effort, api_key
            with preview.container(), st.chat_message("assistant"), st.container(key="insight-report-stream"):
                with st.spinner(f"{provider}에서 답변을 작성하고 있습니다…"):
                    answer = handle_action(stage, question, settings) if ask else None
                    if chart_report:
                        chosen = select_analysis_findings(settings, request_evidence, prompt=saved_prompt,
                                                          question=request_question)
                        answer, blocks = findings_report(chosen, request_evidence.get("확인 범위"))
                        render_findings(blocks, "insight-report-current")
                        request_evidence = {**request_evidence, "보고서 선택": [item["id"] for item in chosen]}
                    elif answer is None:
                        answer = st.write_stream(explain_analysis(
                            settings, request_evidence, prompt=saved_prompt, history=history, question=request_question,
                        )).strip()
                st.caption(f"{provider} · {model}")
            if not answer:
                raise ValueError("완료된 답변이 없습니다. 다시 시도해 주세요.")
            turn = {
                "id": -len(pending) - 1, "question": question, "answer": answer, "prompt": saved_prompt,
                "evidence": json.dumps(request_evidence, ensure_ascii=False, allow_nan=False),
                "provider": provider, "model": model,
            }
        except (OSError, ValueError) as error:
            preview.empty()
            st.error(str(error))
        except sqlite3.Error:
            st.error("답변을 대화 기록에 저장할 수 없습니다.")
        else:
            drafts[conversation_id] = (base_count, [*pending, turn])
            st.rerun()


def reference_info(evidence):
    state = st.session_state
    facts = ("작업 단계", "파일 상태", "파일", "시트", "원본 행", "현재 행", "열 수", "활성 열",
             "열 이름", "선택 열", "EDA 상태", "분석 상태", "그룹 기준", "집계", "집계 대상 열", "요약표 전체 행 수")
    for name in facts:
        if name in evidence:
            value = evidence[name]
            label = ", ".join(value) if isinstance(value, list) else str(value)
            st.text(f"{name}  {label}")
    if "활성 열" in evidence:
        series = state.working[evidence["활성 열"]]
        st.text(f"고유값  {series.nunique():,}")
    if chart := evidence.get("현재 차트"):
        st.text(f"차트  {chart.get('제목') or chart['차트']}")
    if rows := evidence.get("요약표 미리보기"):
        with st.container(key="insights-reference-grid"):
            st.dataframe(rows[:5], hide_index=True, width="stretch")


def question_evidence(stage, evidence, question, scope, current_id, turns):
    state = st.session_state
    request = dict(evidence)
    if stage == "EDA/전처리" and state.get("source_id") and re.search(r"결측|누락|빈\s*값|빈도|고유|분포", question):
        selected = state.analysis_columns
        names = [name for name in selected if name in question]
        missing_only = re.search(r"결측|누락|빈\s*값", question) and not re.search(r"빈도|고유|분포", question)
        if not names:
            names = selected if missing_only else [request["활성 열"]] if "활성 열" in request else selected[:1]
        details = []
        for name in names[:12]:
            series = state.working[name]
            detail = {"열": name, "결측값": int(series.isna().sum()), "고유값": int(series.nunique())}
            if not missing_only:
                counts = series.value_counts(dropna=True)
                frequencies = counts[counts.gt(0)].head(10).rename("건수").rename_axis("값").reset_index()
                detail["빈도 상위 10개"] = table_records(frequencies)
            details.append(detail)
        if details:
            request["질문 대상 열 통계"] = details
    if state.get("source_id") and re.search(r"저장된\s*분석|저장\s*(?:분석\s*)?결과|지난\s*분석", question):
        if current_id is not None:
            request["현재 분석 결과 번호"] = current_id
        archived = [
            {"결과 번호": result_id, "분석 근거": result}
            for result_id, result in list_analysis_results(scope).items() if result_id != current_id
        ]
        if archived:
            request["저장된 분석 결과"] = archived
    if re.search(r"(?:직전|이전|지난|방금)\s*(?:답변|근거|결과)|비교", question):
        if previous := previous_turn_evidence(turns, request):
            request["직전 답변 근거"] = previous
    return request
