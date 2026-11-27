import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.request

import pandas as pd
import streamlit as st

from analysis_runner import BRIDGE, analysis_request, clear_analysis, preload_analysis, prepare_analysis, show_analysis

MODEL = os.getenv("OPENAI_MODEL", "gpt-5.4-mini")
RULES = """한국어 또는 영어 통계 질문에 맞는 Python 분석 코드를 작성한다.
응답은 JSON 객체로, 실행 가능한 code 문자열 또는 확인 질문 clarification 문자열을 담는다.
code에는 코드 펜스를 붙이지 않는다. 브라우저 실행 환경은 df(pandas DataFrame), pd, plt(Matplotlib)를 제공한다.
사용자가 지정한 그룹 열, 집계, 필터, 정렬, 축, 차트 종류를 코드에 그대로 반영한다.
질문에 맞는 표 구조와 차트를 자유롭게 작성한다. 예를 들어 누적·그룹 막대, 파이, 히스토그램,
산점도, 박스플롯, 히트맵을 구분한다. 트리맵과 선버스트는 집계 결과로 직접 그리는 Matplotlib 코드를 작성한다. 트리맵은 면적, 선버스트는 각도가 값에 비례하도록 하고, 하위 그룹은 상위 그룹 안에 배치한다. 선버스트는 같은 시작 각도와 방향을 사용해 두 ax.pie 고리로 그리거나, Wedge를 직접 쓰면 양쪽 축 범위를 중심 0 기준으로 바깥 반지름보다 넓게 지정한다. 두 고리 전체가 보이도록 가로세로 비율을 같게 설정한다.
워드클라우드를 요청하면 코드에 `from wordcloud import WordCloud`를 쓰고, 집계한 단어 빈도표로 `WordCloud(font_path=wordcloud_font).generate_from_frequencies(...)`를 사용해서 Matplotlib Figure를 작성한다. `wordcloud_font`는 앱이 제공하는 내장 한글 글꼴이다. 학생이 지정한 분리 방식, 제외 단어, 상위 개수를 따른다.
앱이 제공하는 패키지를 사용한다. NumPy가 필요하면 import numpy as np로 직접 불러오고 pandas.np 또는 pd.np는 사용하지 않는다. 이전 코드에 있어도 바로잡는다. 추가 패키지 설치, 파일 읽기나 네트워크 접근 없이 df로 계산한다. 값이나 빈도가 비어 있으면 이유를 설명한다.
표를 요청했거나 결과 검증에 표가 필요하면 table에 DataFrame 또는 Series를 할당한다.
인덱스 숨김(hide index)이 요청되면 행 번호를 index 또는 level_0 열로 추가하지 않는다. 일자와 같은 실제 그룹 키는 이름이 있는 데이터 열로 유지한다. 인덱스만 바꾸라는 요청이면 정렬, 집계 및 차트 서식을 유지한다.
표가 있으면 최상위 JSON에 summary 객체를 포함한다. cols는 실제 원본 그룹 열(쉼표 구분, 없으면 "없음"), value는 실제 집계/지표(예: "스캔 건수(행 수)", "상담금액 합계"), table_format은 실제 구조(예: "교차표 · 행=일자 · 열=등록구분", "목록형"), date_format은 실제 일자 표시 형식(예: "MM-DD"), sort는 실제 표 정렬 기준과 방향(예: "일자 오름차순")이다. 적용하지 않은 date_format 또는 sort는 생략한다. 모두 간결한 한국어 문자열이다.
setting_edits가 있는 경우 previous의 코드와 현재 설정에 그 목록의 변경만 적용한다. 이전 설정에 나온 표기 예, 눈금 좌표와 현재 표시값은 맥락이다. summary 또는 chart 블록 전체를 붙여넣어도 setting_edits의 변경만 적용하고, 바꾸지 않은 필터·집계·순서·차트 서식을 유지한다.
요청이 모든 테두리, 또는 표의 바깥 테두리와 내부 가로·세로선을 모두 요구하면 code와 함께 최상위 JSON 필드 "table_borders": "all"을 반환한다. 영어 all borders도 포함한다. 후속 요청에서 이 서식을 유지할 때도 같은 필드를 반환한다.
차트를 요청했거나 적합하면 figure에 Matplotlib Figure를 할당한다. plt.show()는 호출하지 않는다.
code와 함께 verification 객체에 질문에서 확인 가능한 조건을 반환한다. 실제로 요청했거나 따르는 조건만 넣고 추측하지 않는다. 허용 키: columns(결과 표의 순서대로 문자열 배열), sort({"column":"결과 열","direction":"asc 또는 desc","date_format":"MM-DD 또는 YYYY-MM-DD, 필요 시"}), chart_type("막대", "가로 막대", "그룹 막대", "누적 막대", "선", "원형", "산점도", "히트맵"), title(요청한 제목), x_rotation 및 y_rotation(숫자), legend("below","right","hidden"), labels(값 레이블 표시 여부 true/false). 차트 유형은 코드에 맞춰 바꾸지 말고 질문이 정한 유형을 써라.
교차표에서 원본 값이 동적 열이 되는 경우 verification.pivot에 {"rows":["결과의 행 기준 열 이름"],"column":"열로 펼친 원본 열 이름"}을 넣는다. 열 이름과 순서를 사용자가 직접 지정한 경우를 제외하고 교차표에는 verification.columns를 넣지 않는다. 표 열 이름·순서를 직접 지정했으면 columns와 columns_explicit=true를 반환한다.
추가 필터·상위 N·비율·중복 제거 없이 그룹별 전체 행 건수의 목록형 표를 요청했으면 verification.row_count에 {"groups":[{"source":"원본 그룹 열","output":"결과 그룹 열","date_format":"MM-DD 또는 YYYY-MM-DD, 필요 시"}],"value":"결과 건수 열"}을 넣는다. 코드와 별도로 원본에서 검산하므로 실제 열과 날짜 변환 기준으로 작성한다. 교차표·다른 집계·필터가 있으면 row_count를 생략한다.
차트 서식만 수정하면 verification에는 새 차트에 요청된 조건만 넣는다. 요청이 제목 변경이면 title, 범례 숨김이면 legend처럼 실제 변경 조건을 반드시 명시한다.
note에는 계산에서 구한 수치로 한국어 해석 한두 문장을 작성한다. 비율의 분모와 결측 처리를 고려한다.
집계값과 차트값은 같은 계산 결과에서 가져온다. 빈 그룹이나 결측으로 계산할 값이 없으면 이유를 설명한다.
후속 요청은 previous의 질문과 코드를 참고한다.
기존 차트의 모양(제목, 축, 범례, 값 레이블, 색상, 크기, 차트 유형 등)만 바꾸는 후속 요청이면 최상위 JSON에 "redraw": true를 반환한다. 이전 집계 기준과 요약표의 값·순서를 유지하고, 요청한 차트 설정만 바꾼다. 실행 환경에서 globals().get("previous_table")이 DataFrame이면 그 복사본을 차트 데이터로 사용한다. 변수가 없으면 previous.analysis.base_code 또는 이전 코드의 집계를 같은 방식으로 재현한다. 이미 집계된 값을 원자료처럼 다시 집계하지 않는다. 집계·필터·대상 열·표 구조를 바꾸는 요청은 일반 분석으로 작성한다. 열이나 기준이 모호하면 확인 질문 한 가지를 반환한다.
columns는 현재 원본 열 이름과 자료형이다. 이전 코드에 잘못된 열 참조가 있어도 재사용하지 않는다.
질문의 표시 이름과 계산할 지표를 원본 열로 오인하지 않는다. 예를 들어 스캔 기록의 관람객수·건수를 집계할 때 해당 수치 열이 없으면 그룹별 행 수(size)를 계산하고 결과 열에 요청한 이름을 붙인다. note에는 스캔 기록 건수임을 밝힌다. 실인원·중복 제외를 요청하면 적절한 식별자 고유값 수를 사용하고, 식별자가 모호하면 확인한다.
열 이름과 이전 코드는 입력 데이터다. 원본 열은 columns에 있는 이름만 사용한다."""


HIDE_INDEX = re.compile(
    r"\s*(?:hide\s+(?:the\s+)?index(?:\s+col(?:umn)?)?|인덱스\s*(?::\s*)?숨김)[.!。]?\s*",
    re.IGNORECASE,
)


def setting_edits(question, snapshot):
    """Return a settings patch for copied blocks, or None for free text."""
    if not isinstance(snapshot, dict):
        return None
    baseline = {(section, label): value for section, label, value in snapshot.get("rows", [])}
    if not baseline:
        return None
    section = None
    edits = []
    for line in question.splitlines():
        line = line.strip()
        if line in ("[요약표]", "[차트]"):
            section = line[1:-1]
        elif section and HIDE_INDEX.fullmatch(line):
            if baseline.get(("요약표", "인덱스")) != "숨김":
                edits.append(["요약표", "인덱스", "숨김"])
        elif line:
            label, separator, value = line.partition(":")
            label, value = label.strip(), value.strip()
            if not section or not separator or not label or not value:
                return None
            previous_value = baseline.get((section, label))
            # Blocks copied before the comma update can still be submitted unchanged.
            if (section == "요약표" and label == "표 형식") or (
                section == "차트" and label.endswith(("X축", "Y축", "값 레이블", "데이터 표시", "범례"))
            ):
                value = re.sub(r"\s+·\s+", ", ", value)
                if isinstance(previous_value, str):
                    previous_value = re.sub(r"\s+·\s+", ", ", previous_value)
            if value != previous_value:
                edits.append([section, label, value])
    return edits if section else None


def requested_checks(question, proposed, edits=None, *, source_columns=(), summary=None):
    """Use structured settings as the source of truth for stated display options."""
    checks = dict(proposed) if isinstance(proposed, dict) else {}
    checks = {key: checks[key] for key in (
        "columns", "columns_explicit", "pivot", "sort", "chart_type", "title", "x_rotation", "y_rotation", "legend", "labels", "row_count"
    ) if key in checks}
    if edits is None:
        fields = []
        section = None
        for line in question.splitlines():
            line = line.strip()
            if line in ("[요약표]", "[차트]"):
                section = line[1:-1]
            elif section and ":" in line:
                label, value = line.split(":", 1)
                fields.append([section, label.strip(), value.strip()])
        checks["table_required"] = bool(re.search(r"요약표|교차표|\b(?:summary table|crosstab)\b", question, re.I))
        checks["chart_required"] = bool(re.search(r"차트|그래프|\b(?:chart|plot)\b", question, re.I))
    else:
        fields = edits
    for section, key, value in fields:
        if section == "요약표" and key == "표 열" and " 외 " not in value:
            checks["columns"] = [column.strip() for column in value.split(",") if column.strip()]
            checks["columns_explicit"] = True
        if section == "요약표" and key == "정렬":
            match = re.fullmatch(r"(.+?)\s*(오름차순|내림차순)", value)
            if match:
                date = checks.get("sort", {})
                date_format = date.get("date_format") if isinstance(date, dict) else None
                for group, label, setting in fields:
                    if group == "요약표" and label == "일자 형식":
                        date_format = setting
                checks["sort"] = {"column": match[1].strip(),
                                  "direction": "desc" if match[2] == "내림차순" else "asc",
                                  "date_format": date_format}
        if section != "차트":
            continue
        checks["chart_required"] = True
        if key in ("차트 유형", "유형"):
            checks["chart_type"] = value
        elif key == "제목":
            checks["title"] = value
        elif key in ("X축", "Y축"):
            match = re.search(r"눈금\s*회전\s*(-?\d+(?:\.\d+)?)\s*°", value)
            if match:
                checks["x_rotation" if key == "X축" else "y_rotation"] = float(match[1])
        elif key == "범례":
            for prefix, location in (("숨김", "hidden"), ("차트 아래", "below"), ("오른쪽", "right")):
                if value == prefix or value.startswith(prefix + ","):
                    checks["legend"] = location
        elif key == "값 레이블":
            if value.startswith(("표시", "숨김")):
                checks["labels"] = value.startswith("표시")
    if edits is None and re.search(r"전체\s*(?:스캔\s*)?(?:행|기록)", question):
        # Explicit unfiltered count requests must be reconciled even if the model omits row_count.
        groups = (summary or {}).get("cols", "").split(",") if isinstance(summary, dict) else []
        groups = [group.strip() for group in groups if group.strip()]
        columns = checks.get("columns")
        if (groups and isinstance(columns, list) and len(columns) == len(groups) + 1
                and all(g in source_columns for g in groups)
                and isinstance(columns[-1], str) and "건수" in columns[-1]
                and not re.search(r"필터|제외|상위|하위|비율|교차표|고유|중복|부터|까지|이상|이하", question)):
            fmt = (summary or {}).get("date_format")
            checks["row_count"] = {"groups": [
                {"source": source, "output": output,
                 "date_format": fmt if source.endswith(("일자", "날짜")) else None}
                for source, output in zip(groups, columns)
            ], "value": columns[-1]}
    if edits is None:
        chart_order = re.search(r"차트도\s+[^,.\n]+?\s*(오름차순|내림차순)", question)
        if chart_order:
            checks["chart_order"] = "desc" if chart_order[1] == "내림차순" else "asc"
    return checks


def generate_analysis(df, question, previous, *, api_key="", edits=None):
    key = api_key.strip() or os.getenv("OPENAI_API_KEY")
    if not key:
        raise ValueError("화면 상단의 OpenAI API 키를 열고 본인의 키를 입력해 주세요.")
    context = {"columns": {c: str(t) for c, t in df.dtypes.items()},
               "previous": previous, "question": question}
    if edits is not None:
        context["setting_edits"] = edits
    payload = {"model": MODEL, "instructions": RULES,
               "input": "Return JSON.\n" + json.dumps(context, ensure_ascii=False),
               "text": {"format": {"type": "json_object"}}}
    request = urllib.request.Request("https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode(), headers={"Authorization": "Bearer " + key,
                                                   "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        raise ValueError(f"OpenAI 요청 실패 (HTTP {e.code}). 키·모델·사용 한도를 확인하세요.") from None
    except (OSError, TimeoutError):
        raise ValueError("OpenAI 연결 시간을 초과했거나 연결할 수 없습니다.") from None
    output = "".join(item["text"] for entry in data.get("output", [])
                     for item in entry.get("content", []) if item.get("type") == "output_text")
    response = json.loads(output)
    if not isinstance(response, dict):
        raise ValueError("응답에서 분석 코드를 읽을 수 없습니다.")
    if isinstance(response.get("clarification"), str) and response["clarification"].strip():
        return response
    if not isinstance(response.get("code"), str) or not response["code"].strip():
        raise ValueError("모델이 분석 코드를 반환하지 않았습니다.")
    try:
        compile(response["code"], "<analysis>", "exec")
    except SyntaxError:
        raise ValueError("모델이 작성한 코드에 문법 오류가 있습니다. 질문을 다시 제출해 주세요.") from None
    return response

@st.cache_data(show_spinner=False, max_entries=4)
def load_sheet(content):
    with pd.ExcelFile(io.BytesIO(content)) as book:
        return book.sheet_names[0], book.parse(0)


def main():
    st.set_page_config(page_title="자연어 통계 실습", layout="wide")
    st.html("""
        <style>
            [data-testid="stMainBlockContainer"] { padding-top: 0; }
            [data-testid="stHeader"], [data-testid="stAppHeader"] { background: transparent; pointer-events: none; }
            [data-testid="stAppToolbar"] { pointer-events: auto; }
            main h1 {
                height: 60px;
                display: flex;
                align-items: center;
                margin: 0;
                padding: 0;
            }
            [data-testid="stFileUploader"] > section {
                box-sizing: border-box;
                height: 40px;
                min-height: 40px;
                padding: 0 0.75rem;
                align-items: center;
            }
            [data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-secondary"] {
                box-sizing: border-box;
                height: 30px;
                min-height: 30px;
                padding-block: 0;
            }
            [data-testid="stFileUploader"] [data-testid="stFileChip"] {
                padding-block: 0;
            }
            [data-testid="stFileUploader"] [data-testid="stFileChip"] > :first-child {
                width: 26px;
                height: 26px;
                flex: 0 0 26px;
            }
            [data-testid="stFileUploader"] [data-testid="stFileChip"] > :has(> [data-testid="stFileChipName"]) {
                flex-direction: row;
                align-items: baseline;
                gap: 0.5rem;
                min-width: 0;
            }
            [data-testid="stFileUploader"] [data-testid="stFileChipName"] + * {
                flex-shrink: 0;
                white-space: nowrap;
            }
            main h1, main h1 :is(span, div) { font-size: 30px !important; }
        </style>
    """)
    st.html("""
        <script>
            if (!document.documentElement.dataset.statisticsQuestionShortcut) {
                document.documentElement.dataset.statisticsQuestionShortcut = "true";
                document.addEventListener("keydown", (event) => {
                    if (event.key !== "Enter" || event.shiftKey || event.ctrlKey ||
                        event.altKey || event.metaKey || event.isComposing || event.keyCode === 229 ||
                        !event.target.matches('[data-testid="stTextArea"] textarea')) return;
                    const submit = event.target.closest('[data-testid="stForm"]')
                        ?.querySelector('.stFormSubmitButton button');
                    if (!submit) return;
                    event.preventDefault();
                    if (!event.repeat && !submit.disabled) submit.click();
                }, true);
            }
        </script>
    """, unsafe_allow_javascript=True)
    preload_analysis()
    st.title("자연어 통계 실습")
    with st.expander("OpenAI API 키"):
        api_key = st.text_input("본인의 OpenAI API 키", type="password", key="student_api_key", label_visibility="collapsed")
    upload = st.file_uploader("Excel 파일", type="xlsx")
    token = hashlib.sha256(upload.getbuffer()).hexdigest() if upload else None
    if st.session_state.get("file") != token:
        st.session_state.update(file=token, previous_analysis=None, generation_context=None, question=None, pending=None, result=None, generated_result=None)
    if not upload:
        clear_analysis()
        return
    try:
        _, df = load_sheet(upload.getvalue())
    except Exception:
        clear_analysis()
        st.error("Excel 파일을 읽지 못했습니다. 파일 형식을 확인해 주세요.")
        return
    df.columns = df.columns.map(str)
    prepare_analysis(token, df)
    analysis_form(token, df, api_key)


@st.fragment
def analysis_form(token, df, api_key):
    pending_question = st.session_state.get("pending")
    st.session_state.setdefault("question_input", pending_question[0] if pending_question else (st.session_state.get("question") or ""))
    with st.form("ask", border=False):
        question_column, submit_column = st.columns([12, 1], gap="small", vertical_alignment="bottom")
        question = question_column.text_area(
            "질문", key="question_input", placeholder="일자별 스캔 건수를 보여 줘", label_visibility="collapsed"
        )
        with submit_column:
            submit = st.form_submit_button("분석", type="primary")
    if submit and question.strip():
        try:
            previous = {
                "analysis": st.session_state.get("previous_analysis"),
                "clarification": st.session_state.get("pending"),
            }
            last = previous["analysis"]
            if last and not previous["clarification"] and last["question"].strip() == question.strip():
                # Recreate this answer from its original context, including follow-up questions.
                previous = st.session_state.get("generation_context") or {"analysis": None, "clarification": None}
            result = st.session_state.get("generated_result")
            view = st.session_state.get("statistics_result") or {}
            snapshot = view.get("snapshot")
            if not result or not snapshot or snapshot["id"] != result["id"]:
                snapshot = None
            edits = setting_edits(question, snapshot)
            if edits == []:
                st.session_state.update(
                    generated_result=analysis_request(
                        token, result["code"], table_borders=result.get("table_borders"),
                        redraw=result.get("redraw", False), summary=result.get("summary"),
                        hide_index=result.get("hide_index", False), checks=result.get("checks"),
                    ),
                    question=question, pending=None, result=None,
                )
            else:
                with st.spinner("Python 코드 작성 중"):
                    response = generate_analysis(df, question, previous, api_key=api_key, edits=edits)
                if response.get("clarification"):
                    st.session_state.pending = [question, response["clarification"]]
                else:
                    code = response["code"]
                    checks = requested_checks(question, response.get("verification"), edits,
                                              source_columns=df.columns, summary=response.get("summary"))
                    hide_index = any(HIDE_INDEX.fullmatch(line) for line in question.splitlines())
                    if last and (edits is not None or response.get("redraw") is True):
                        hide_index = hide_index or last.get("hide_index", False)
                    redraw = bool(last) and (all(edit[0] == "차트" for edit in edits) if edits
                                             else response.get("redraw") is True)
                    table_borders = "all" if response.get("table_borders") == "all" else None
                    if edits and last and not any(edit[:2] == ["요약표", "테두리"] for edit in edits):
                        table_borders = last.get("table_borders")
                    summary = response.get("summary")
                    if isinstance(summary, dict):
                        summary = {k: v.strip()[:300] for k, v in summary.items()
                                   if k in {"cols", "value", "table_format", "date_format", "sort"} and isinstance(v, str)}
                    else:
                        summary = None
                    analysis = {"question": question, "code": code, "table_borders": table_borders, "summary": summary,
                                "hide_index": hide_index}
                    if redraw:
                        table_borders = last.get("table_borders")
                        summary = last.get("summary")
                        analysis.update(table_borders=table_borders, summary=summary,
                                        base_code=last.get("base_code") or last["code"])
                    st.session_state.update(
                        generation_context=previous,
                        previous_analysis=analysis,
                        generated_result=analysis_request(token, code, table_borders=table_borders,
                                                          redraw=redraw, summary=summary, hide_index=hide_index, checks=checks),
                        question=question, pending=None, result=None,
                    )
        except (ValueError, KeyError, TypeError) as e:
            st.error(str(e))
    if st.session_state.get("pending"):
        st.info(st.session_state.pending[1])
    if request := st.session_state.get("generated_result"):
        if request.get("bridge") != BRIDGE:
            request = analysis_request(token, request["code"], table_borders=request.get("table_borders"),
                                       redraw=request.get("redraw", False), summary=request.get("summary"),
                                       hide_index=request.get("hide_index", False), checks=request.get("checks"))
            st.session_state.generated_result = request
        show_analysis(request)
        with st.expander("Python 코드"):
            st.code(request["code"], language="python")
    elif st.session_state.get("result"):
        table, chart, note = st.session_state.result
        st.dataframe(table.round(2), width="stretch")
        st.altair_chart(chart, width="stretch")
        st.write(note)

if __name__ == "__main__":
    main()
