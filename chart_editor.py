from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from numbers import Real
from pathlib import Path

import pandas as pd

from analysis import analysis_rows


@dataclass(frozen=True)
class RawSummary:
    columns: tuple[str, ...]


@dataclass(frozen=True)
class ChartChoice:
    label: str
    kind: str
    group_counts: tuple[int, ...] | None
    primary: str = "X축 기준"
    secondary: str = ""
    positive_parts: bool = False


CHART_CHOICES = (
    ChartChoice("막대", "bar", (1,)),
    ChartChoice("그룹막대", "bar", (2,), secondary="범례"),
    ChartChoice("누적막대", "bar", (2,), secondary="누적 구분"),
    ChartChoice("선", "line", (1, 2), secondary="범례"),
    ChartChoice("산점도", "scatter", (1, 2), secondary="Y축 기준"),
    ChartChoice("버블", "bubble", (1, 2), secondary="Y축 기준", positive_parts=True),
    ChartChoice("히트맵", "heat", (1, 2), secondary="Y축 기준"),
    ChartChoice("트리맵", "tree", (1, 2), "상위 구분", "하위 구분", True),
    ChartChoice("파이", "pie", (1,), "조각 구분", positive_parts=True),
    ChartChoice("선버스트", "sunburst", (2,), "안쪽 고리", "바깥 고리", True),
    ChartChoice("히스토그램", "hist", None, ""),
)
CHOICE_BY_LABEL = {choice.label: choice for choice in CHART_CHOICES}
DATE_FORMATS = {"yyyy-mm-dd": "%Y-%m-%d", "mm-dd": "%m-%d", "dd": "%d"}
EDITOR_MOCKUP = Path(__file__).with_name("mockup").joinpath("mockup.html")


def available_charts(table, groups):
    if table.empty:
        return []
    measure = table.iloc[:, -1]
    if not measure.map(isfinite).all():
        return []
    positive_parts = measure.ge(0).all() and measure.gt(0).any()
    return [
        choice for choice in CHART_CHOICES
        if (choice.group_counts is None or len(groups) in choice.group_counts)
        and (not choice.positive_parts or positive_parts)
    ]


def _number(value):
    if isinstance(value, (date, datetime)):
        instant = pd.Timestamp(value)
        return (instant.tz_localize("UTC") if instant.tzinfo is None else instant).timestamp() * 1000
    if isinstance(value, Real) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def _label(value, name, formats):
    if isinstance(value, (date, datetime)):
        return value.strftime(DATE_FORMATS.get(formats.get(name), "%Y-%m-%d"))
    return str(value)


def _domain(values):
    unique = list(dict.fromkeys(values))
    numeric = {value: _number(value) for value in unique}
    if all(value is not None for value in numeric.values()):
        return dict(sorted(numeric.items(), key=lambda item: item[1]))
    return {value: rank for rank, value in enumerate(sorted(unique, key=str))}


def _model(choice, measure, primary="", secondary="", **data):
    return dict(startType=choice.kind, startTitle=choice.label, chartTypes=[choice.kind],
                startLayout="누적" if choice.label == "누적막대" else "그룹",
                axisTitle=primary, seriesTitle=secondary, measureTitle=measure, **data)


def grouped_model(table, choice, roles, formats):
    measure = table.columns[-1]
    if choice.kind == "hist":
        return _model(choice, measure, defaultTitle=f"{measure} 분포", values=[table[measure].tolist()],
                      hours=[""], seriesNames=[""], axisNumbers=[])
    primary, *others = roles
    title_group = " · ".join(roles) if choice.kind in ("tree", "sunburst") else primary
    secondary = others[0] if others else None
    if secondary is not None and choice.kind in ("tree", "sunburst"):
        primary, secondary = secondary, primary
    x_domain = _domain(table[primary].tolist())
    series_domain = _domain(table[secondary].tolist()) if secondary is not None else {"": 0}
    x_index = {value: index for index, value in enumerate(x_domain)}
    series_index = {value: index for index, value in enumerate(series_domain)}
    values = [[None] * len(x_domain) for _ in series_domain]
    if secondary is None:
        for x, value in table[[primary, measure]].itertuples(index=False, name=None):
            values[0][x_index[x]] = float(value)
    else:
        for x, y, value in table[[primary, secondary, measure]].itertuples(index=False, name=None):
            values[series_index[y]][x_index[x]] = float(value)
    two_axis = choice.kind == "scatter" and secondary is not None
    return _model(choice, measure, primary, secondary or "", defaultTitle=f"{title_group}별 {measure}",
                  values=values, hours=[_label(value, primary, formats) for value in x_domain],
                  seriesNames=[_label(value, secondary, formats) for value in series_domain],
                  categoryKeys=list(map(str, x_domain)), seriesKeys=list(map(str, series_domain)),
                  axisNumbers=list(x_domain.values()), twoAxisScatter=two_axis,
                  seriesCoordinates=list(series_domain.values()) if two_axis else [])


def raw_scatter_model(table, x, y, formats):
    points = analysis_rows(table, [x, y])
    for name in (x, y):
        points = points.loc[points[name].map(lambda value: str(value).strip() != "")]
    if points.empty:
        return None
    data = list(points[[x, y]].itertuples(index=False, name=None))
    x_domain = _domain([x_value for x_value, _ in data])
    data.sort(key=lambda point: x_domain[point[0]])
    y_values = [y_value for _, y_value in data]
    numeric_y = all(isinstance(value, Real) and _number(value) is not None for value in y_values)
    y_domain = {} if numeric_y else _domain(y_values)
    return _model(CHOICE_BY_LABEL["산점도"], y, x, raw=True, defaultTitle=f"{x} · {y} 산점도",
                  values=[[float(value) for value in y_values] if numeric_y else [y_domain[value] for value in y_values]],
                  hours=[_label(x_value, x, formats) for x_value, _ in data],
                  axisNumbers=[x_domain[x_value] for x_value, _ in data], seriesNames=[""],
                  pointYLabels=[_label(value, y, formats) for value in y_values],
                  yTicks=[[position, _label(value, y, formats)] for value, position in y_domain.items()])


def _replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"목업 차트 편집기에서 {before[:55]!r} 연결 지점을 확인할 수 없습니다.")
    return source.replace(before, after, 1)


def show_editor(*args, **kwargs):
    from analysis_chart_display import show_editor as display
    return display(*args, **kwargs)
