from chart_editor import CHART_CHOICES, _label, _model


MATRIX_KINDS = {"크로스탭": "cross", "열 간 상관": "pearson", "고유값 간 연관": "phi"}


def matrix_cells(table, spec):
    return table.iloc[:-1, :-1] if spec.kind == "크로스탭" else table


def matrix_chart_choices(cells, spec):
    cross = spec.kind == "크로스탭"
    pearson = spec.kind == "열 간 상관"
    valid = cells.notna()
    if pearson:
        pairs = (valid.iat[row, col] for row in range(len(cells)) for col in range(row + 1, len(cells.columns)))
        if not any(pairs):
            return []
    elif not valid.to_numpy().any():
        return []

    series_sizes = valid.sum(axis=0 if cross else 1)
    nonzero = cells.fillna(0).ne(0).to_numpy().any()
    stack_series = cells.shape[0 if spec.unit == "열 %" else 1]
    excluded = {"누적막대", "파이", "트리맵", "선버스트"} if not cross else set()
    if not nonzero:
        excluded.update(("버블", "파이", "트리맵", "선버스트"))
    if not series_sizes.ge(2).any():
        excluded.add("선")
    if series_sizes.gt(0).sum() < 2:
        excluded.add("그룹막대")
    if stack_series < 2:
        excluded.add("누적막대")
    return [choice for choice in CHART_CHOICES if choice.label not in excluded]


def matrix_chart_slices(cells, spec, chart):
    if chart not in ("막대", "파이") and not (chart in ("트리맵", "선버스트") and spec.unit != "건수"):
        return {}
    panel = cells.T if spec.unit == "열 %" else cells
    options = {}
    for index, (name, values) in enumerate(panel.iterrows()):
        candidates = values.drop(values.index[index]) if spec.kind == "열 간 상관" else values
        if (candidates.notna() if chart == "막대" else candidates.gt(0)).any():
            options[index] = _label(name, "", {})
    return options


def matrix_chart_model(cells, spec, choice, slice_index=None):
    kind = MATRIX_KINDS[spec.kind]
    axis_title, series_title = ("비교 항목", "항목") if kind == "pearson" else spec.columns[::-1]
    unit = spec.unit if kind == "cross" else "계수"
    measure = {"cross": unit, "pearson": "피어슨 상관계수", "phi": "파이 계수"}[kind]
    subtitle = ""
    transpose = (
        (slice_index is not None and unit == "열 %")
        or (choice.label == "누적막대" and unit != "열 %")
        or (kind == "cross" and choice.label in ("그룹막대", "선", "산점도"))
    )
    if transpose:
        cells = cells.T
        axis_title, series_title = series_title, axis_title

    hours = [_label(value, "", {}) for value in cells.columns]
    series_names = [_label(value, "", {}) for value in cells.index]
    values = cells.astype(object).where(cells.notna(), None).values.tolist()
    if slice_index is not None:
        subtitle = f"{series_title} {series_names[slice_index]}"
        indices = [i for i in range(len(hours)) if kind != "pearson" or i != slice_index]
        hours = [hours[i] for i in indices]
        values = [[values[slice_index][i] for i in indices]]
        series_names = [series_names[slice_index]]
    elif choice.kind == "hist" or (choice.kind == "scatter" and kind == "pearson"):
        entries = []
        pairs = []
        for row, series in enumerate(values):
            for col, value in enumerate(series):
                if value is not None and (kind != "pearson" or row < col):
                    entries.append(value)
                    if choice.kind == "scatter":
                        pairs.append(f"{series_names[row]} × {hours[col]}")
        values, series_names, series_title = [entries], [""], ""
        hours, axis_title = ([""], "") if choice.kind == "hist" else (pairs, "항목 쌍")

    model = _model(choice, measure, axis_title, series_title,
                   values=values, hours=hours, seriesNames=series_names, axisNumbers=list(range(len(hours))),
                   matrixKind=kind, matrixUnit=unit, matrixStyleKey=f"{kind}:{choice.label}:{unit}")
    model["startTitle"] = " · ".join(filter(None, (measure, choice.label, subtitle)))
    if kind == "pearson":
        title = f"{measure} {'분포' if choice.kind == 'hist' else choice.label}"
    else:
        title = f"{' · '.join(spec.columns)}별 {measure}"
        if choice.kind == "hist":
            title += " 분포"
    model["defaultTitle"] = f"{title} · {subtitle}" if subtitle else title
    return model
