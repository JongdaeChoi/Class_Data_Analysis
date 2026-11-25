import json
from math import isfinite

from chart_details import has_color_scale
from insight_comparisons import candidate, grouped_comparisons, number, raw_comparisons
from report_providers import OLLAMA_MODEL as DEFAULT_MODEL, generate_ollama_report as generate_report
from workbook import column_kind, profile

SHEET_EXPLANATION = "시트 전체 해석"
ANALYSIS_EXPLANATION = "현재 표·차트 해석"
SCAN_COLUMNS = {"등록번호", "스캔일자", "스캔시간", "참여행사"}
SHEET_DISTRIBUTIONS = ("스캔일자", "스캔시간", "카테고리", "등록구분", "참여행사", "국가")


def count_unit(frame):
    return "스캔 건수" if SCAN_COLUMNS.issubset(frame.columns) else "행 건수"


def sheet_explanation_evidence(frame, *, raw_rows):
    overview, statistics = profile(frame)
    distributions = {}
    for name in SHEET_DISTRIBUTIONS:
        if name not in frame:
            continue
        counts = frame[name].value_counts()
        top = counts.head(5).rename("건수").rename_axis("값").reset_index()
        if not top.empty:
            distributions[name] = {
                "상위 값": table_records(top),
                "기타 건수": int(counts.sum() - top["건수"].sum()),
                "결측 건수": int(frame[name].isna().sum()),
            }
    return {
        "요청 범위": SHEET_EXPLANATION,
        "전처리 전 행": raw_rows,
        "전처리 후 전체 행": len(frame),
        "행의 단위": count_unit(frame),
        "열 수": len(frame.columns),
        "완전히 같은 행의 중복 건수": int(frame.duplicated().sum()),
        "결측 셀 수": int(overview["결측값"].sum()) if not overview.empty else 0,
        "컬럼요약": table_records(overview.head(24)),
        "요약한 열 수": min(len(overview), 24),
        "주요 분포": distributions,
        "수치 열 분포": table_records(
            statistics.drop(index=["등록번호", "스캔시간"], errors="ignore")
            .head(8).rename_axis("열").reset_index()
        ) if not statistics.empty else [],
    }


def analysis_explanation_evidence(analysis, table=None):
    evidence = {key: value for key, value in analysis.items() if key not in {
        "전체 요약표의 상위 3행", "요약표 미리보기", "표의 숫자 열 통계", "현재 차트"
    }}
    evidence["요청 범위"] = ANALYSIS_EXPLANATION
    chart = analysis.get("현재 차트", {})
    if chart:
        evidence["현재 차트"] = {key: value for key, value in chart.items() if key not in {
            "편집 설정", "요약표 미리보기", "표의 숫자 열 통계"
        }}
    if table is None:
        return evidence
    if analysis.get("집계") == "원본":
        candidates = raw_comparisons(table, chart)
        if chart.get("표시된 점 수", len(table)) < len(table):
            evidence["확인 범위"] = (
                f"선택한 두 축에 유효한 값이 있는 {chart['표시된 점 수']:,}행을 기준으로 합니다."
            )
    else:
        if len(table) <= 64:
            records = table_records(table)
            if len(json.dumps(records, ensure_ascii=False).encode("utf-8")) <= 24_000:
                evidence["전체 요약표"] = records
        if analysis.get("열별 집계"):
            method = analysis["집계"]
            unit = analysis["단위"]
            candidates = [
                candidate(f"{name} · {method} {number(value)}", table.columns,
                          [[name, value]], unit, "text")
                for name, value in table.head(64).itertuples(index=False, name=None)
                if isfinite(value)
            ]
            evidence["확인 범위"] = "각 집계에는 해당 열의 유효한 값만 사용했습니다."
            if len(table) > len(candidates):
                evidence["확인 범위"] += f"해석 후보는 {len(table):,}개 열 중 {len(candidates):,}개입니다."
        else:
            candidates = grouped_comparisons(table, analysis["그룹 기준"], analysis["집계"], chart)
            used, total = analysis.get("분석에 사용한 행"), analysis.get("전처리 후 전체 행")
            if used is not None and total is not None and used < total:
                evidence["확인 범위"] = f"선택 열의 결측값·비유한값을 제외한 {used:,}행을 집계했습니다(전체 {total:,}행)."
    evidence["발견 후보"] = [{"id": f"C{index}", **item} for index, item in enumerate(candidates, 1)]
    return evidence


def analysis_period(table):
    date_columns = [name for name in table.columns if column_kind(table[name]) == "날짜"]
    if not date_columns:
        return None
    column = "스캔일자" if "스캔일자" in date_columns else date_columns[0]
    dates = table[column].dropna()
    if dates.empty:
        return None
    return {
        "기준 열": column,
        "시작일": dates.min().date().isoformat(),
        "종료일": dates.max().date().isoformat(),
    }


def previous_turn_evidence(turns, current):
    if turns:
        stored = json.loads(turns[-1]["evidence"])
        previous = {
            key: value for key, value in stored.items()
            if key not in {"저장된 분석 결과", "현재 분석 결과 번호", "직전 답변 근거"}
        }
        if previous != {key: current.get(key) for key in previous}:
            return previous
        return stored.get("직전 답변 근거")
    return None


def report_evidence(result, selected, chart, aggregation, total_rows, *, preview_limit=24):
    table = result.table
    evidence = {
        "선택 열": selected,
        "차트": chart or "없음",
        "집계": aggregation if chart not in ("히스토그램", "산점도") else "해당 없음",
        "전처리 후 전체 행": total_rows,
        "분석에 사용한 행": result.rows_used,
    }
    if chart != "히스토그램":
        evidence["요약표 전체 행 수"] = len(table)
        evidence["요약표 미리보기"] = table_records(table.head(preview_limit))
    else:
        evidence["구간 수(그룹 포함)"] = len(table)
        evidence["구간별 건수 미리보기"] = table_records(table.nlargest(preview_limit, "건수"))

    if chart == "산점도":
        evidence["피어슨 상관계수"] = result.correlation
        return evidence

    statistics = {}
    for name, series in table.items():
        if column_kind(series) == "숫자":
            statistics[name] = json.loads(series.describe().to_json())
    evidence["표의 숫자 열 통계"] = statistics
    return evidence


def table_records(table):
    return json.loads(table.to_json(orient="records", date_format="iso"))


def current_chart_evidence(result, figure, chart, columns, aggregation, total_rows, *, color=None):
    table = result.table
    preview_limit = 40
    context = {"제목": figure.layout.title.text}
    if chart != "원형":
        context["X축"] = figure.layout.xaxis.title.text
        context["Y축"] = figure.layout.yaxis.title.text
    categorical_color = color and not has_color_scale(figure)
    if color:
        context["색상 그룹 기준" if categorical_color else "연속 색상 기준"] = color
    if chart == "히트맵":
        context["셀의 값"] = table.columns[-1]
    if chart == "원형":
        context["조각의 범주"] = columns[0]
        context["조각의 값"] = table.columns[-1]
    if result.note:
        context["해석 참고"] = result.note

    context.update(report_evidence(result, columns, chart, aggregation, total_rows, preview_limit=preview_limit))
    if chart == "산점도":
        context["표의 내용"] = "X·Y의 기초 통계와 피어슨 상관계수. 개별 점 좌표는 제공하지 않음."
        if categorical_color:
            groups = [{"그룹": trace.name, "점 건수": len(trace.x)} for trace in figure.data]
            context["색상 그룹 수"] = len(groups)
            context["색상 그룹별 점 건수"] = sorted(
                groups, key=lambda group: group["점 건수"], reverse=True,
            )[:preview_limit]
    else:
        context["표의 범위"] = "전체" if len(table) <= preview_limit else "일부"
        if len(table) > preview_limit and chart != "히스토그램":
            value_column = table.columns[-1]
            context["가장 큰 값 (전체 차트)"] = table_records(table.nlargest(3, value_column))
            context["가장 작은 값 (전체 차트)"] = table_records(table.nsmallest(3, value_column))
    return context
