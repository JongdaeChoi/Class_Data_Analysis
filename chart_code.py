import ast

import plotly.express as px

from analysis import STACKED_BAR
from workbook import column_kind


def named_call(node, owner, method=None):
    return (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name) and node.func.value.id == owner
        and (method is None or node.func.attr == method)
    )


def chart_keywords(call, allowed):
    options = {}
    for item in call.keywords:
        if item.arg not in allowed or item.arg in options or not isinstance(item.value, ast.Constant):
            raise ValueError("차트 코드에는 지원되는 인수와 직접 입력한 값만 사용할 수 있습니다.")
        options[item.arg] = item.value.value
    if "title" in options and not isinstance(options["title"], str):
        raise ValueError("차트 제목에는 텍스트를 사용해 주세요.")
    return options


def draw_chart_code(code, table, groups):
    error = "AI가 반환한 Python 차트 코드를 실행할 수 없습니다. 요청을 다시 입력해 주세요."
    if len(code) > 2000:
        raise ValueError(error)
    try:
        body = ast.parse(code).body
    except SyntaxError as cause:
        raise ValueError(error) from cause
    if len(body) != 1 or not isinstance(body[0], ast.Assign):
        raise ValueError(error)
    assignment = body[0]
    call = assignment.value
    if (len(assignment.targets) != 1 or not isinstance(assignment.targets[0], ast.Name)
            or assignment.targets[0].id != "fig" or not named_call(call, "px") or len(call.args) != 1):
        raise ValueError(error)

    method = call.func.attr
    measure = table.columns[-1]
    data = call.args[0]
    if method == "imshow" and named_call(data, "table", "pivot") and not data.args:
        axes = chart_keywords(data, {"index", "columns", "values"})
        options = chart_keywords(call, {"title"})
        x, y = axes.get("columns"), axes.get("index")
        if x == y or x not in groups or y not in groups or len(groups) != 2 or axes.get("values") != measure:
            raise ValueError("히트맵은 요약표의 두 그룹 기준과 집계값을 사용해야 합니다.")
        if table[x].nunique() > 60 or table[y].nunique() > 60:
            raise ValueError("히트맵의 각 축은 최대 60개 그룹까지 표시합니다.")
        figure = px.imshow(table.pivot(**axes), labels={"color": measure}, **options)
        figure.update_traces(coloraxis=None, colorbar_title=measure)
        return figure, "히트맵", None
    sort_column = None
    ascending = True
    if named_call(data, "table", "sort_values") and len(data.args) == 1 and isinstance(data.args[0], ast.Constant):
        sort_column = data.args[0].value
        ascending = chart_keywords(data, {"ascending"}).get("ascending", True)
        if sort_column not in groups or not isinstance(ascending, bool):
            raise ValueError("정렬에는 요약표의 그룹 기준과 True 또는 False를 사용해 주세요.")
    elif not isinstance(data, ast.Name) or data.id != "table":
        raise ValueError(error)

    if method == "pie":
        options = chart_keywords(call, {"names", "values", "title"})
        if len(groups) != 1 or options.get("names") not in groups or options.get("values") != measure:
            raise ValueError("원형 차트는 요약표의 그룹 기준 하나와 집계값을 사용해야 합니다.")
        if table[measure].lt(0).any() or not table[measure].gt(0).any():
            raise ValueError("원형 차트에는 음수가 없어야 하며 양수가 하나 이상 필요합니다.")
        if sort_column is None:
            return px.pie(table, **options), "원형", None
        ordered = table.sort_values(sort_column, ascending=ascending, key=(
            lambda values: values.astype(str) if column_kind(values) == "텍스트/범주" else values
        ))
        return px.pie(ordered, **options).update_traces(sort=False), "원형", None

    if method not in ("bar", "line"):
        raise ValueError(error)
    extras = {"barmode"} if method == "bar" else {"markers"}
    options = chart_keywords(call, {"x", "y", "color", "title", "facet_col"} | extras)
    x, color = options.get("x"), options.get("color")
    grouping = [value for value in (x, color, options.get("facet_col")) if value is not None]
    if x not in groups or options.get("y") != measure or (sort_column is not None and sort_column != x):
        raise ValueError("차트의 축과 색상에는 현재 요약표의 그룹 기준과 집계값을 사용해 주세요.")
    if len(grouping) != len(groups) or set(groups) != set(grouping):
        raise ValueError("요약표의 그룹 기준을 X축, 색상 또는 패싯으로 모두 지정해 주세요.")
    if color is not None:
        table = table.assign(**{color: table[color].astype(str)})
    values = table[x]
    if column_kind(values) == "텍스트/범주":
        values = values.astype(str)
    if method == "line":
        if not isinstance(options.get("markers", True), bool):
            raise ValueError("markers에는 True 또는 False를 사용해 주세요.")
        order = values.sort_values(ascending=ascending).index
        return px.line(table.loc[order], **options), "선", color

    mode = options.pop("barmode", "group")
    if mode not in ("group", "stack", "relative") or (mode != "group" and color is None):
        raise ValueError("누적 막대에는 X축과 색상에 서로 다른 그룹 기준을 지정해 주세요.")
    stacked = mode != "group"
    if stacked and table[measure].lt(0).any():
        mode = "relative"
    if sort_column is not None or stacked:
        categories = values.sort_values(ascending=ascending).astype(str).drop_duplicates().tolist()
        table = table.assign(**{x: values.astype(str)})
        options["category_orders"] = {x: categories}
    figure = px.bar(table, barmode=mode, **options)
    figure.update_xaxes(type="category")
    return figure, STACKED_BAR if stacked else "막대", color
