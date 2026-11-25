from dataclasses import dataclass

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from workbook import column_kind

COUNT = "건수"
STACKED_BAR = "누적 막대"
BAR_CHARTS = ("막대", STACKED_BAR)


def smallest_mode(values):
    modes = values.mode()
    return modes.iloc[0] if not modes.empty else np.nan


AGGREGATIONS = {COUNT: "size", "합계": "sum", "평균": "mean", "중앙값": "median", "최빈값": smallest_mode}


@dataclass
class AnalysisResult:
    table: pd.DataFrame
    figure: go.Figure | None
    rows_used: int
    note: str = ""
    correlation: float | None = None


def chart_options(frame, x, y=None, z=None):
    x_kind = column_kind(frame[x])
    y_kind = column_kind(frame[y]) if y is not None else None
    charts = []
    if x_kind == "숫자" and z is None:
        charts.append("히스토그램")
    if z is None or y_kind == "숫자":
        charts.append("막대")
    if x_kind in ("날짜", "숫자") and y_kind == "숫자":
        charts.append("선")
    if x_kind in ("텍스트/범주", "논리값") and z is None and (y is None or y_kind == "숫자"):
        charts.append("원형")
    if x_kind == "숫자" and y_kind == "숫자":
        charts.append("산점도")
    if y is not None and (z is None or column_kind(frame[z]) == "숫자"):
        charts.append("히트맵")
    return charts


def summary_fields(frame, x, y, z, chart):
    if chart == "히트맵":
        return [x, y], z
    if y is not None and column_kind(frame[y]) == "숫자":
        return [name for name in (x, z) if name is not None], y
    return [name for name in (x, y, z) if name is not None], None


def aggregate(data, groups, metric, aggregation):
    label = aggregation if aggregation == COUNT else f"{metric} {aggregation}"
    while label in data.columns:
        label += " (집계)"
    if not groups:
        method = AGGREGATIONS[aggregation]
        if aggregation == COUNT:
            value = len(data)
        else:
            value = getattr(data[metric], method)() if isinstance(method, str) else method(data[metric])
        return pd.DataFrame({label: [value]}), label
    grouped = data.groupby(groups, sort=False, observed=True)
    if aggregation == COUNT:
        values = grouped.size()
    else:
        values = grouped[metric].agg(AGGREGATIONS[aggregation])
    return values.reset_index(name=label), label


def analysis_rows(frame, columns):
    data = frame[list(dict.fromkeys(columns))].copy()
    for name in data.columns:
        if column_kind(data[name]) == "숫자":
            data[name] = data[name].replace([np.inf, -np.inf], np.nan)
    return data.dropna()


def build_summary(frame, groups, metric, aggregation):
    data = analysis_rows(frame, groups + ([metric] if metric is not None else []))
    if len(data) == 0:
        return AnalysisResult(pd.DataFrame(), None, 0, "선택한 조건에 집계할 행이 없습니다.")
    table, _ = aggregate(data, groups, metric, aggregation)
    return AnalysisResult(table, None, len(data))


def build_column_summary(frame, aggregation):
    """Aggregate each selected column over its own eligible values."""
    numeric_columns = [name for name, series in frame.items() if column_kind(series) == "숫자"]
    data = frame if aggregation == COUNT else frame[numeric_columns]
    data = data.replace([np.inf, -np.inf, ""], np.nan)
    valid = data.count()
    values = valid if aggregation == COUNT else data.agg(AGGREGATIONS[aggregation]).loc[valid.gt(0)]
    table = values.rename(aggregation).rename_axis("열 이름").reset_index()
    rows_used = int(data.notna().any(axis=1).sum())
    return AnalysisResult(table, None, rows_used, "집계할 값이 없습니다." if table.empty else "")


def summarize_columns(frame, methods, include_empty=False):
    parts = [build_column_summary(frame, method) for method in methods]
    table = pd.concat([part.table.set_index("열 이름") for part in parts], axis=1)
    order = frame.columns if include_empty else [name for name in frame if name in table.index]
    table = table.reindex(order).rename_axis("열 이름").reset_index()
    return AnalysisResult(table, None, max(part.rows_used for part in parts), "집계할 값이 없습니다.")


def summarize_groups(frame, groups, metric, methods):
    parts = []
    rows_used = 0
    for method in methods:
        result = build_summary(frame, groups, None if method == COUNT else metric, method)
        rows_used = max(rows_used, result.rows_used)
        name = method if method == COUNT else f"{metric}({method})"
        while name in groups:
            name += " (집계)"
        if result.table.empty:
            table = frame[groups].iloc[:0].copy()
            table[name] = pd.Series(dtype="float64")
        else:
            table = result.table.set_axis([*groups, name], axis=1)
        parts.append(table.set_index(groups) if groups else table)
    table = pd.concat(parts, axis=1)
    if groups:
        if len(groups) == 1 and column_kind(frame[groups[0]]) == "숫자":
            table = table.sort_index(ascending=False)
        table = table.reset_index()
    return AnalysisResult(table, None, rows_used, "선택한 조건에 집계할 행이 없습니다.")


def histogram(data, x, y):
    if y is not None and data[y].nunique() > 30:
        return AnalysisResult(pd.DataFrame(), None, 0, "그룹이 30개를 넘습니다. 필터를 적용하거나 Y를 해제해 주세요.")
    bin_count = min(30, max(1, int(np.ceil(np.sqrt(len(data))))))
    values = data[x].to_numpy(dtype=float)
    if np.abs(values).max() > 1e300:
        return AnalysisResult(pd.DataFrame(), None, 0, "숫자의 절댓값이 너무 커서 히스토그램 구간을 계산할 수 없습니다.")
    edges = np.histogram_bin_edges(values, bins=bin_count)
    figure = go.Figure()
    rows = []
    columns = ["구간 시작", "구간 끝", "건수"] + (["그룹"] if y is not None else [])
    series = data.groupby(y, sort=False, observed=True) if y is not None else [(None, data)]
    for name, part in series:
        counts = np.histogram(part[x].to_numpy(dtype=float), bins=edges)[0]
        figure.add_bar(x=(edges[:-1] + np.diff(edges) / 2), y=counts, width=np.diff(edges),
                       name=str(name) if y is not None else "건수")
        for start, end, count in zip(edges[:-1], edges[1:], counts):
            row = [start, end, int(count)]
            rows.append(row + ([name] if y is not None else []))
    figure.update_layout(barmode="overlay", xaxis_title=x, yaxis_title=COUNT, showlegend=y is not None)
    figure.update_traces(opacity=0.72 if y is not None else 1)
    return AnalysisResult(pd.DataFrame(rows, columns=columns), figure, len(data),
                          "각 구간은 시작값을 포함하며, 마지막 구간은 끝값도 포함합니다.")


def build_analysis(frame, x, y, z, chart, aggregation):
    groups, metric = summary_fields(frame, x, y, z, chart)
    if chart is None and aggregation == COUNT:
        groups = [name for name in (x, y, z) if name is not None]
        metric = None
    raw_chart = chart in ("히스토그램", "산점도")
    if raw_chart:
        required = [name for name in (x, y, z) if name is not None]
    else:
        required = groups + ([metric] if metric is not None else [])
    data = analysis_rows(frame, required)
    if data.empty:
        return AnalysisResult(pd.DataFrame(), None, 0, "선택한 열에 함께 분석할 값이 없습니다.")

    if chart == "히스토그램":
        return histogram(data, x, y)
    if chart == "산점도":
        figure = px.scatter(data, x=x, y=y, color=z)
        table = data[[x, y]].describe().T.rename_axis("열").reset_index()
        table.columns = ["열", "건수", "평균", "표준편차", "최소", "25%", "중앙값", "75%", "최대"]
        correlation = None
        if data[x].nunique() > 1 and data[y].nunique() > 1:
            points = data[[x, y]].astype(float)
            scaled = points / points.abs().max()
            coefficient = scaled[x].corr(scaled[y])
            if np.isfinite(coefficient):
                correlation = float(coefficient)
        return AnalysisResult(table, figure, len(data), "표는 산점도에 표시한 X와 Y의 기초 통계입니다.", correlation)

    table, _ = aggregate(data, groups, metric, aggregation)
    figure, note = summary_figure(table, groups, chart)
    return AnalysisResult(table, figure, len(data), note)


def summary_chart_options(frame, groups):
    if not groups:
        return []
    charts = ["막대"]
    if len(groups) > 1:
        charts.append(STACKED_BAR)
    if column_kind(frame[groups[0]]) in ("날짜", "숫자"):
        charts.append("선")
    if len(groups) == 1:
        charts.append("원형")
    if len(groups) == 2:
        charts.append("히트맵")
    return charts


def summary_figure(table, groups, chart):
    if chart is None or table.empty:
        return None, ""
    x, *series = groups
    if chart == STACKED_BAR and not series:
        return None, "누적 막대를 그리려면 그룹 기준이 두 개 이상인 요약표가 필요합니다."
    label = table.columns[-1]
    color = None
    plot_data = table
    if chart in (*BAR_CHARTS, "선") and series:
        color = series[0]
        if len(series) == 1:
            plot_data = table.assign(**{color: table[color].astype(str)})
        else:
            color = " · ".join(series)
            while color in table.columns:
                color += " (그룹)"
            combined = [repr(values) for values in table[series].itertuples(index=False, name=None)]
            plot_data = table.assign(**{color: combined})
    if chart in BAR_CHARTS:
        barmode = "group"
        if chart == STACKED_BAR:
            barmode = "relative" if table[label].lt(0).any() else "stack"
            values = table[x]
            if column_kind(values) == "텍스트/범주":
                values = values.astype(str)
            categories = values.sort_values().astype(str).drop_duplicates().tolist()
            plot_data = plot_data.assign(**{x: values.astype(str)})
        figure = px.bar(plot_data, x=x, y=label, color=color, barmode=barmode)
        figure.update_xaxes(type="category")
        if chart == STACKED_BAR:
            figure.update_xaxes(categoryorder="array", categoryarray=categories)
    elif chart == "선":
        figure = px.line(plot_data.sort_values(x), x=x, y=label, color=color, markers=True)
    elif chart == "원형":
        if (table[label] < 0).any() or not table[label].gt(0).any():
            return None, "원형 차트에는 음수가 없어야 하며 양수가 하나 이상 필요합니다."
        figure = px.pie(table, names=x, values=label)
    elif chart == "히트맵":
        y = groups[1]
        if table[x].nunique() > 60 or table[y].nunique() > 60:
            return None, "히트맵의 각 축은 최대 60개 그룹까지 표시합니다."
        matrix = table.pivot(index=y, columns=x, values=label)
        figure = go.Figure(go.Heatmap(x=matrix.columns.map(str), y=matrix.index.map(str),
                                     z=matrix.to_numpy(), colorbar={"title": label}))
        figure.update_layout(xaxis_title=x, yaxis_title=y)
        figure.update_xaxes(type="category")
        figure.update_yaxes(type="category")
    else:
        figure = None
    return figure, ""
