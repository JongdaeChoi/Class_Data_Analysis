import ast
import base64
import gzip
import json
import uuid
from pathlib import Path

import streamlit as st

# This document runs in an opaque-origin iframe. Python runs in its worker.
FRAME = r"""<!doctype html>
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net; worker-src blob:; connect-src https://cdn.jsdelivr.net">
<script>
const boot = (withWordcloud) => {
    const cdn = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
    const ready = (async () => {
        importScripts(cdn + "pyodide.js");
        const python = await loadPyodide({indexURL: cdn});
        const packages = withWordcloud ? ["pandas", "matplotlib", "wordcloud"] : ["pandas", "matplotlib"];
        await python.loadPackage(packages);
        const font = "__STATISTICS_KOREAN_FONT__";
        if (font) python.FS.writeFile("/tmp/NanumGothic-Regular.ttf", Uint8Array.from(atob(font), c => c.charCodeAt(0)));
        for (const name of ["fetch", "XMLHttpRequest", "WebSocket", "EventSource", "WebTransport", "importScripts", "Worker", "SharedWorker"]) {
            Object.defineProperty(self, name, {value: undefined});
        }
        await python.runPythonAsync("import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot\nimport pandas");
        return python;
    })();
    ready.then(() => postMessage({ready: true}), () => postMessage({error: withWordcloud
        ? "워드클라우드 실행 환경을 준비하지 못했습니다." : "Python 실행 환경을 준비하지 못했습니다."}));
    let sheet;
    onmessage = async ({data}) => {
        try {
            const python = await ready;
            // Sheet payload: gzip-table-v1.
            if (data.prepareSheet !== undefined) {
                sheet?.destroy();
                sheet = null;
                if (data.prepareSheet === null) {
                    postMessage({prepared: data.revision});
                    return;
                }
                const scope = python.toPy({dataset: data.prepareSheet});
                try {
                    sheet = python.runPython("import base64, gzip, io, pandas as pd\nwith gzip.open(io.BytesIO(base64.b64decode(dataset)), mode='rt', encoding='utf-8') as stream:\n    frame = pd.read_json(stream, orient='table')\nframe", {globals: scope});
                    postMessage({prepared: data.revision});
                } finally {
                    scope.destroy();
                }
                return;
            }
            const scope = python.toPy({
                program: data.code, prior_summary: JSON.stringify(data.prior_summary ?? null),
                hide_index: data.hide_index === true, checks_json: JSON.stringify(data.checks ?? {}),
            });
            scope.set("source_sheet", sheet);
            try {
                const output = await python.runPythonAsync(data.bridge, {globals: scope});
                postMessage({id: data.id, result: JSON.parse(output)});
            } finally {
                scope.destroy();
            }
        } catch (error) {
            const lines = String(error).trim().split("\n");
            // Pyodide prefixes the traceback with "PythonError: Traceback ...".
            const details = lines.reverse().map(line => line.trim()).find(line =>
                /^(?:[\w.]+(?:Error|Exception)|Exception|StopIteration)(?:\s*:|$)/.test(line) &&
                !/^PythonError:\s*Traceback\b/.test(line));
            const fallback = lines.find(line => line.trim() && !line.includes("Traceback"));
            postMessage({id: data.id, error: details || fallback || "Python 분석 실행 중 오류가 발생했습니다."});
        }
    };
};
let worker, runtimeReady = false, withWordcloud = false, timer;
let sheetToken = null, dataset = null, revision = 0, loadedRevision = 0;
let pending = null, active = null;

function send(message) { parent.postMessage({statisticsRunner: true, ...message}, "*"); }

function resetWorker() {
    clearTimeout(timer);
    worker?.terminate();
    worker = null;
    runtimeReady = false;
    loadedRevision = -1;
    active = null;
}

function advance() {
    if (!worker || !runtimeReady || active) return;
    if (pending?.needs_wordcloud && !withWordcloud) {
        resetWorker();
        start();
        return;
    }
    if (loadedRevision !== revision) {
        active = {revision};
        timer = setTimeout(() => fail("Excel 시트를 준비하지 못했습니다."), 60000);
        worker.postMessage({prepareSheet: dataset, revision});
        return;
    }
    if (!pending) return;
    const request = pending;
    pending = null;
    active = {revision, id: request.id};
    timer = setTimeout(() => fail("분석 실행 시간이 20초를 초과했습니다."), 20000);
    worker.postMessage(request);
}

function start() {
    if (worker) { advance(); return; }
    withWordcloud = pending?.needs_wordcloud === true;
    const url = URL.createObjectURL(new Blob(["(" + boot.toString() + ")(" + withWordcloud + ")"], {type: "text/javascript"}));
    worker = new Worker(url);
    URL.revokeObjectURL(url);
    timer = setTimeout(() => fail("Python 실행 환경 준비에 실패했습니다."), 60000);
    const currentWorker = worker;
    worker.onmessage = ({data}) => {
        if (currentWorker !== worker) return;
        clearTimeout(timer);
        if (data.ready) {
            runtimeReady = true;
            // A new worker starts without a sheet, including after error recovery.
            loadedRevision = sheetToken === null ? revision : -1;
        } else if (data.prepared !== undefined) {
            loadedRevision = data.prepared;
            active = null;
        } else if (!runtimeReady || !active?.id || !data.id) {
            fail(data.error || "Python 실행 환경을 준비하지 못했습니다.");
            return;
        } else {
            if (active.revision === revision && active.id === data.id) send(data);
            active = null;
        }
        advance();
    };
    worker.onerror = () => {
        if (currentWorker === worker) fail("브라우저에서 Python 실행 환경을 열 수 없습니다.");
    };
}

function fail(error) {
    const failed = active;
    const retryBasic = !runtimeReady && withWordcloud && pending && !pending.needs_wordcloud;
    resetWorker();
    if (failed?.id && failed.revision === revision) send({id: failed.id, error});
    else if ((!failed || failed.revision === revision) && !retryBasic && pending) {
        send({id: pending.id, error});
        pending = null;
    }
    if (pending || (failed && failed.revision !== revision && sheetToken)) start();
}

addEventListener("message", event => {
    if (event.source !== parent) return;
    if (event.data?.statisticsSheet) {
        const next = event.data.statisticsSheet;
        if (next.token !== sheetToken) {
            pending = null;
            sheetToken = next.token;
            dataset = next.dataset ?? null;
            revision++;
            if (worker || sheetToken) start();
        }
        return;
    }
    if (!event.data?.statisticsRun || !sheetToken || event.data.request.sheet_token !== sheetToken) return;
    pending = event.data.request;
    start();
});
send({connected: true});
start();
</script>"""

BRIDGE = r"""
import base64
import io
import json
import contextlib
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure
from matplotlib.font_manager import fontManager
from matplotlib.text import Text
import pandas as pd


def chart_settings(fig):
    from matplotlib.container import BarContainer
    from matplotlib.collections import PathCollection, QuadMesh
    from matplotlib.colors import to_hex
    from matplotlib.patches import Wedge
    from matplotlib.text import Annotation

    def visible_text(labels):
        return [label for label in labels if label.get_visible() and label.get_text()]

    def tick_format(axis):
        formatter = axis.get_major_formatter()
        if axis.get_scale() == "linear":
            try:
                sample = formatter(12345.67)
                if isinstance(sample, str) and sample and not sample.isspace():
                    return f"표기 예 {sample}"
            except (ArithmeticError, TypeError, ValueError, IndexError):
                pass
        labels = visible_text(axis.get_ticklabels())
        return f"표시 예 {labels[0].get_text()}" if labels else "자동"

    def axis_settings(axis):
        labels = visible_text(axis.get_ticklabels())
        if not axis.get_visible() or not axis.axes.axison:
            return "숨김"
        rotations = sorted({(label.get_rotation() + 180) % 360 - 180 for label in labels})
        rotation = ", ".join(f"{angle:g}°" for angle in rotations)
        title = axis.label.get_text() or "제목 없음"
        limits = ""
        if axis.get_scale() == "linear" and not axis.get_units():
            lo, hi = axis.get_view_interval()
            limits = f" · 범위 {lo:,.6g} ~ {hi:,.6g}"
        ticks = f"눈금 회전 {rotation} · {tick_format(axis)}" if labels else "눈금 레이블 숨김"
        return f"{title} · {ticks}{limits}"

    def legend_settings(legend):
        if legend is None or not legend.get_visible():
            return "숨김"
        loc = legend._loc
        location = next((k for k, v in legend.codes.items() if v == loc), None)
        names = {"best": "자동", "upper right": "오른쪽 위", "upper left": "왼쪽 위",
                 "lower left": "왼쪽 아래", "lower right": "오른쪽 아래", "right": "오른쪽",
                 "center left": "왼쪽 가운데", "center right": "오른쪽 가운데",
                 "lower center": "아래 가운데", "upper center": "위 가운데", "center": "가운데"}
        title = legend.get_title().get_text()
        # Anchor and alignment are distinct when bbox_to_anchor is specified.
        anchor = getattr(legend, "_bbox_to_anchor", None)
        alignment = names.get(location, "사용자 지정")
        if anchor is not None and legend.axes is not None:
            (x0, _), (_, y1) = legend.axes.transAxes.inverted().transform(anchor.get_points())
            if y1 < 0:
                alignment = f"차트 아래 · 정렬 {alignment}"
            elif x0 > 1:
                alignment = f"차트 오른쪽 · 정렬 {alignment}"
            else:
                alignment = f"사용자 지정 위치 · 정렬 {alignment}"
        series = ", ".join(t.get_text() for t in visible_text(legend.get_texts())[:8])
        return " · ".join(filter(None, [alignment, title, series]))

    axes = [ax for ax in fig.axes if ax.get_visible() and ax.get_label() != "<colorbar>"]
    size = " × ".join(f"{n:g}" for n in fig.get_size_inches()) + "인치"
    settings = [["크기", size]]
    if fig.get_suptitle():
        settings.append(["전체 제목", fig.get_suptitle()])
    if fig.legends:
        settings.append(["전체 범례", legend_settings(fig.legends[0])])

    for index, ax in enumerate(axes, 1):
        prefix = f"차트 {index} " if len(axes) > 1 else ""
        bars = [c for c in ax.containers if isinstance(c, BarContainer) and len(c.patches)]
        wedges = [p for p in ax.patches if isinstance(p, Wedge) and p.get_visible()]
        lines = [line for line in ax.lines if line.get_visible()]
        charts = []
        if bars:
            positions = [c.patches[0].get_x() if c.orientation == "vertical" else
                         c.patches[0].get_y() for c in bars]
            baselines = [p.get_y() if c.orientation == "vertical" else p.get_x()
                         for c in bars for p in c.patches]
            layout = "누적 " if len(bars) > 1 and any(baselines) and len(set(positions)) == 1 else (
                "그룹 " if len(set(positions)) > 1 else "")
            direction = "가로 " if bars[0].orientation == "horizontal" else ""
            charts.append(f"{layout}{direction}막대")
        if wedges:
            charts.append("원형·고리" if any(p.width for p in wedges) else "원형")
        if lines and not bars:
            charts.append("선")
        if any(isinstance(c, PathCollection) for c in ax.collections):
            charts.append("산점도")
        if ax.images or any(isinstance(c, QuadMesh) for c in ax.collections):
            charts.append("이미지·격자")
        settings.append([prefix + "차트 유형", " / ".join(charts) or "사용자 지정"])
        titles = [ax.get_title(loc=loc) for loc in ("left", "center", "right")]
        settings.append([prefix + "제목", " / ".join(filter(None, titles)) or "없음"])
        if ax.axison and not wedges:
            settings.extend([[prefix + "X축", axis_settings(ax.xaxis)], [prefix + "Y축", axis_settings(ax.yaxis)]])
        labels = [
            label for label in visible_text(ax.texts)
            if re.search(r"\d", label.get_text()) and
            (isinstance(label, Annotation) or label.get_transform() is ax.transData)
        ]
        label_offsets = {label.xyann[1] for label in labels if isinstance(label, Annotation)
                         and label.anncoords == "offset points"}
        placement = {1: "위", 0: "기준점", -1: "아래"}
        offset_directions = {0 if y == 0 else (1 if y > 0 else -1) for y in label_offsets}
        position = f" · 위치 {placement[next(iter(offset_directions))]}" if len(offset_directions) == 1 else ""
        settings.append([prefix + "값 레이블",
                         ("표시" + position + " · 예 " + ", ".join(t.get_text() for t in labels[:3])) if labels else "숨김"])
        marks = []
        for container in bars[:8]:
            patch = container.patches[0]
            name = container.get_label()
            thickness = patch.get_width() if container.orientation == "vertical" else patch.get_height()
            marks.append(f"{name if not name.startswith('_') else '막대'} {to_hex(patch.get_facecolor())} · 너비 {thickness:g}")
        if not bars:
            for line in lines[:8]:
                try:
                    color = to_hex(line.get_color())
                except ValueError:
                    continue
                name = line.get_label()
                marks.append(f"{name if not name.startswith('_') else '선'} {color} · 굵기 {line.get_linewidth():g}")
        if marks:
            settings.append([prefix + "데이터 표시", " / ".join(marks)])
        settings.append([prefix + "범례", legend_settings(ax.get_legend())])
    return settings

def verify_output(checks, table, fig, settings, source, pivot_axis=None, index_columns=()):
    passed, errors = [], []

    def check(condition, label):
        (passed if condition else errors).append(label)

    def date_values(series, pattern):
        if pattern in ("MM-DD", "YYYY-MM-DD"):
            formats = {"MM-DD": "%m-%d", "YYYY-MM-DD": "%Y-%m-%d"}
            return pd.to_datetime(series, errors="coerce").dt.strftime(formats[pattern])
        return series

    if checks.get("table_required"):
        check(table is not None, "요약표 표시")
    if checks.get("chart_required"):
        check(fig is not None, "차트 표시")
    columns = checks.get("columns")
    fixed_columns = isinstance(columns, list) and bool(columns) and all(isinstance(c, str) for c in columns)
    actual_columns = list(map(str, table.columns)) if table is not None else []
    pivot = checks.get("pivot")
    row_columns = list(index_columns)
    dynamic_pivot = isinstance(pivot_axis, str) and pivot_axis in source.columns
    if isinstance(pivot, dict) and isinstance(pivot.get("column"), str) and pivot["column"] in source:
        rows = pivot.get("rows")
        if isinstance(rows, list) and rows and all(isinstance(c, str) for c in rows):
            row_columns = rows
            dynamic_pivot = True
            check(pivot_axis is None or pivot_axis == pivot["column"], "교차표 열 기준")
    if dynamic_pivot:
        if not row_columns and fixed_columns and pivot_axis in columns:
            row_columns = columns[:columns.index(pivot_axis)]
        if not row_columns:
            for name in actual_columns:
                if name not in source.columns or name == pivot_axis:
                    break
                row_columns.append(name)
        check(bool(row_columns) and actual_columns[:len(row_columns)] == row_columns
              and len(actual_columns) > len(row_columns)
              and len(actual_columns) == len(set(actual_columns)), "교차표의 행·열 구조")
    if fixed_columns and (not dynamic_pivot or checks.get("columns_explicit") is True):
        if actual_columns == columns:
            check(True, "표의 열과 순서")
        else:
            def preview(names):
                return ", ".join(names[:8]) + (f" 외 {len(names) - 8}개" if len(names) > 8 else "")
            check(False, f"표의 열과 순서 (요청: {preview(columns)} / 결과: {preview(actual_columns) or '없음'})")

    sort = checks.get("sort")
    if isinstance(sort, dict) and sort.get("direction") in ("asc", "desc"):
        column = sort.get("column")
        values = table[column] if table is not None and isinstance(column, str) and column in table else None
        ordered = False
        if isinstance(values, pd.Series):
            nonmissing = values.dropna()
            pattern = sort.get("date_format")
            if pattern in ("MM-DD", "YYYY-MM-DD"):
                fmt = "%m-%d" if pattern == "MM-DD" else "%Y-%m-%d"
                dates = pd.to_datetime(nonmissing, format=fmt, errors="coerce")
                check(dates.notna().all() and dates.dt.strftime(fmt).eq(nonmissing.astype(str)).all(), "날짜 표시 형식")
            ordered = (nonmissing.is_monotonic_decreasing if sort["direction"] == "desc"
                       else nonmissing.is_monotonic_increasing)
        check(ordered, "표 정렬")

    row_count = checks.get("row_count")
    if isinstance(row_count, dict) and isinstance(row_count.get("groups"), list) and row_count["groups"]:
        specs = row_count["groups"]
        value = row_count.get("value")
        valid = isinstance(value, str) and all(
            isinstance(g, dict) and isinstance(g.get("source"), str) and isinstance(g.get("output"), str)
            for g in specs
        )
        if valid:
            inputs = [g["source"] for g in specs]
            outputs = [g["output"] for g in specs]
            valid = (table is not None and len(set(outputs + [value])) == len(outputs) + 1
                     and all(c in source for c in inputs) and all(c in table for c in outputs + [value]))
        if valid:
            keys = pd.DataFrame({g["output"]: date_values(source[g["source"]], g.get("date_format")) for g in specs})
            expected = keys.groupby(outputs, dropna=True).size().rename(value).reset_index()
            actual = table[outputs + [value]].copy()
            actual[value] = pd.to_numeric(actual[value], errors="coerce")
            try:
                pd.testing.assert_frame_equal(
                    actual.sort_values(outputs).reset_index(drop=True),
                    expected.sort_values(outputs).reset_index(drop=True),
                    check_dtype=False,
                )
            except AssertionError:
                valid = False
        check(valid, "원본과 그룹별 건수")
        if valid and fig is not None and len(outputs) == 1 and len(fig.axes) == 1:
            from matplotlib.container import BarContainer

            ax = fig.axes[0]
            bars = [c for c in ax.containers if isinstance(c, BarContainer)]
            lines = [line for line in ax.lines if line.get_visible() and len(line.get_ydata())]
            plot_counts = positions = None
            axis = ax.xaxis
            if len(bars) == 1:
                container = bars[0]
                plot_counts = container.datavalues
                if container.orientation == "horizontal":
                    axis = ax.yaxis
                    positions = [bar.get_y() + bar.get_height() / 2 for bar in container.patches]
                else:
                    positions = [bar.get_x() + bar.get_width() / 2 for bar in container.patches]
            elif not bars and len(lines) == 1:
                plot_counts = lines[0].get_ydata()
                positions = lines[0].get_xdata(orig=False)
            if plot_counts is not None:
                plotted = pd.to_numeric(pd.Series(plot_counts), errors="coerce")
                check(plotted.sort_values().tolist() == actual[value].sort_values().tolist(),
                      "차트 값과 요약표")
                ticks = [(position, label.get_text().strip())
                         for position, label in zip(axis.get_ticklocs(), axis.get_ticklabels())
                         if label.get_visible() and label.get_text().strip()]
                output_keys = actual[outputs[0]].astype(str).str.strip()
                if positions is not None and ticks and len(positions) == len(output_keys):
                    plotted_keys = [min(ticks, key=lambda tick: abs(tick[0] - position))[1]
                                    for position in positions]
                    if set(plotted_keys) == set(output_keys) and output_keys.is_unique:
                        by_key = dict(zip(output_keys, actual[value]))
                        check(plotted.tolist() == [by_key[key] for key in plotted_keys],
                              "차트 항목별 값")
                        direction = checks.get("chart_order")
                        if direction in ("asc", "desc"):
                            chart_keys = [key for _, key in sorted(
                                zip(positions, plotted_keys), reverse=axis.get_inverted()
                            )]
                            source_keys = actual[outputs[0]]
                            if pd.api.types.is_numeric_dtype(source_keys):
                                order = dict(zip(output_keys, source_keys))
                                chart_keys = [order[key] for key in chart_keys]
                            check(chart_keys == sorted(chart_keys, reverse=direction == "desc"),
                                  "차트 항목 순서")


    types = {"막대", "가로 막대", "그룹 막대", "누적 막대", "선", "원형", "산점도", "히트맵"}
    wanted = checks.get("chart_type")
    if isinstance(wanted, str):
        wanted = re.sub(r"\s*(?:차트|그래프)$", "", wanted).strip()
        wanted = {"라인": "선", "파이": "원형", "stacked bar": "누적 막대",
                  "grouped bar": "그룹 막대", "bar": "막대", "line": "선"}.get(wanted.lower(), wanted)
    if isinstance(wanted, str) and wanted in types:
        observed = [v for k, v in settings if k.endswith("차트 유형")]
        if wanted == "막대":
            match = any("막대" in v and "가로" not in v for v in observed)
        elif wanted == "가로 막대":
            match = any("가로 막대" in v for v in observed)
        elif wanted == "히트맵":
            match = any("이미지·격자" in v for v in observed)
        else:
            match = any(wanted in v.split(" / ") for v in observed)
        check(match, "차트 유형")

    title = checks.get("title")
    if isinstance(title, str) and title:
        titles = [v for k, v in settings if k.endswith("제목")]
        check(title in titles, "차트 제목")
    for axis in ("x", "y"):
        angle = checks.get(axis + "_rotation")
        if type(angle) in (int, float):
            normalized = (angle + 180) % 360 - 180
            actual = [v for k, v in settings if k.endswith(axis.upper() + "축")]
            rotation = re.compile(rf"눈금 회전 {normalized:g}°(?:\s*·|$)")
            check(bool(actual) and all(rotation.search(v) for v in actual), f"{axis.upper()}축 눈금 회전")
    legend = checks.get("legend")
    if legend in ("hidden", "below", "right"):
        legends = [v for k, v in settings if k.endswith("범례")]
        if legend == "hidden":
            match = bool(legends) and all(v == "숨김" for v in legends)
        else:
            places = ("차트 아래", "아래 가운데") if legend == "below" else ("오른쪽", "차트 오른쪽")
            match = any(v.startswith(places) for v in legends)
        check(match, "범례 위치 또는 표시")
    labels = checks.get("labels")
    if type(labels) is bool:
        observed = [v for k, v in settings if k.endswith("값 레이블")]
        check(bool(observed) and any(v.startswith("표시") for v in observed) == labels, "값 레이블 표시")
    if errors:
        raise ValueError("결과 검증 실패 — " + ", ".join(errors))
    return passed


df = source_sheet.copy(deep=True)
font_path = Path("/tmp/NanumGothic-Regular.ttf")
prior_summary = json.loads(prior_summary)
namespace = {"df": df, "pd": pd, "plt": plt,
             "wordcloud_font": str(font_path) if font_path.is_file() else None}
if prior_summary is not None:
    namespace["previous_table"] = pd.DataFrame(prior_summary["data"], columns=prior_summary["columns"])
plt.close("all")
try:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        exec(compile(program, "<analysis>", "exec"), namespace)
    table = namespace.get("table")
    pivot_axis = None
    index_columns = ()
    is_series = isinstance(table, pd.Series)
    if is_series:
        table = table.to_frame()
    if table is not None:
        if not isinstance(table, pd.DataFrame):
            raise TypeError("table은 pandas DataFrame 또는 Series여야 합니다.")
        pivot_axis = table.columns.name
        index = table.index
        index_columns = tuple(str(name) for name in index.names if name is not None)
        if hide_index:
            levels = [i for i, name in enumerate(index.names)
                      if name is not None and name not in table.columns]
            if levels:
                table = table.reset_index(level=levels)
        elif any(name is not None for name in index.names) or (
            not isinstance(index, pd.RangeIndex) and
            (is_series or isinstance(index, pd.MultiIndex) or not pd.api.types.is_integer_dtype(index.dtype))
        ):
            table = table.reset_index()
        if hide_index:
            # Some generated code has already materialized the positional index.
            row_numbers = [name for name in ("index", "level_0")
                           if name in table.columns and name not in source_sheet.columns and name not in index.names
                           and isinstance(table[name], pd.Series)
                           and pd.api.types.is_integer_dtype(table[name].dtype)
                           and table[name].is_unique]
            table = table.drop(columns=row_numbers)
    fig = namespace.get("figure")
    if fig is None and plt.get_fignums():
        fig = plt.gcf()
    if fig is not None and not isinstance(fig, Figure):
        raise TypeError("figure는 Matplotlib Figure여야 합니다.")
    image = None
    settings = []
    if fig is not None:
        if font_path.is_file():
            if not any(font.fname == str(font_path) for font in fontManager.ttflist):
                fontManager.addfont(str(font_path))
            for label in fig.findobj(Text):
                if re.search(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]", label.get_text()):
                    families = label.get_fontfamily()
                    if "NanumGothic" not in families:
                        label.set_fontfamily([*families, "NanumGothic"])
        buffer = io.BytesIO()
        fig.savefig(buffer, format="png", dpi=110, bbox_inches="tight")
        image = base64.b64encode(buffer.getvalue()).decode("ascii")
        try:
            settings = chart_settings(fig)
        except Exception:
            settings = [["설정", "이 차트의 세부 설정을 읽을 수 없습니다."]]
    note = str(namespace.get("note") or "")
    if table is None and image is None and not note:
        raise ValueError("생성한 코드에서 table, figure 또는 note를 지정해 주세요.")
    checks = json.loads(checks_json)
    checked_table = table
    if prior_summary is not None:
        checked_table = pd.DataFrame(prior_summary["data"], columns=prior_summary["columns"])
    if prior_summary is not None:
        pivot_axis = prior_summary.get("pivot_axis")
        index_columns = prior_summary.get("index_columns", ())
    verified = verify_output(checks, checked_table, fig, settings, source_sheet,
                             pivot_axis=pivot_axis, index_columns=index_columns)
    output = {
        "verified": verified,
        "table": ({**json.loads(table.to_json(orient="split", date_format="iso")),
                   "pivot_axis": pivot_axis, "index_columns": index_columns} if table is not None else None),
        "image": image,
        "settings": settings,
        "note": note
    }
finally:
    plt.close("all")
json.dumps(output, ensure_ascii=False)
"""

# Streamlit's trusted page relays data to the iframe and displays plain outputs.
MOUNT_FRAME = r"""
function mountStatisticsFrame(frameSource) {
    const previous = window.statisticsAnalysisFrame;
    if (previous?.source !== frameSource || previous?.protocol !== 2) {
        previous?.controller?.abort();
        previous?.frame.remove();
        const controller = new AbortController();
        const frame = document.createElement("iframe");
        frame.hidden = true;
        frame.setAttribute("sandbox", "allow-scripts");
        frame.srcdoc = frameSource;
        window.statisticsAnalysisFrame = {
            frame, controller, source: frameSource, protocol: 2, connected: false, waiting: null, current: null,
            token: previous?.sheet?.token, sheet: previous?.sheet, lastResult: previous?.lastResult
        };
        const channel = window.statisticsAnalysisFrame;
        window.addEventListener("message", (event) => {
            if (event.source !== channel.frame.contentWindow || !event.data?.statisticsRunner) return;
            if (event.data.connected) {
                channel.connected = true;
                if (channel.sheet) channel.frame.contentWindow.postMessage({statisticsSheet: channel.sheet}, "*");
                if (channel.waiting) {
                    channel.frame.contentWindow.postMessage({statisticsRun: true, request: channel.waiting}, "*");
                    channel.waiting = null;
                }
                return;
            }
            if (!channel.current || event.data.id !== channel.current.id) return;
            channel.current.render(event.data);
        }, {signal: controller.signal});
        document.body.append(frame);
    }
    window.dispatchEvent(new Event("statistics-frame-ready"));
}
"""

VIEW = r"""
function mountStatisticsResult(target, request, publish) {
    const channel = window.statisticsAnalysisFrame;
    if (!target.isConnected || target.dataset.requestId !== request.id) return;
    if (channel?.token !== request.sheet_token) {
        window.addEventListener("statistics-sheet-ready", () => mountStatisticsResult(target, request, publish), {once: true});
        return;
    }
    if (channel.current?.id === request.id && channel.current.output) {
        showStatisticsResult(target, channel.current.output, request.table_borders);
        publishResult(publish, request, channel.current.output);
        return;
    }
    if (channel.current?.id === request.id) {
        channel.current.target = target;
        channel.current.publish = publish;
        return;
    }
    const prior = request.redraw && channel.lastResult?.image ? channel.lastResult : null;
    const current = {
        target,
        publish,
        id: request.id,
        render(message) {
            if (request.redraw && !message.error && !message.result.image) {
                message = {error: "차트 다시 그리기에 실패했습니다."};
            }
            if (prior && !message.error) {
                message.result.table = prior.table;
                message.result.summary = prior.summary;
                message.result.note ||= prior.note;
            }
            if (!message.error) {
                message.result.summary ??= request.summary;
                message.result.hide_index = request.hide_index;
                channel.lastResult = message.result;
            }
            current.output = prior && message.error ? {result: prior, warning: message.error} : message;
            if (current.target.dataset.requestId === request.id) {
                showStatisticsResult(current.target, current.output, request.table_borders);
                publishResult(current.publish, request, current.output);
            }
        }
    };
    channel.current = current;
    if (prior) request = {...request, prior_summary: prior.table};
    target.textContent = "Python 코드 실행 중…";
    if (channel.connected) {
        channel.frame.contentWindow.postMessage({statisticsRun: true, request}, "*");
    } else {
        channel.waiting = request;
    }
}
function settingRows(result, tableBorders) {
    const rows = [];
    const {table, summary, settings, image} = result;
    const singleLine = value => String(value).replace(/\s+/g, " ").trim();
    if (table) {
        const headers = table.columns.slice(0, 12).map(singleLine).join(", ");
        rows.push(["요약표", "그룹 열", summary?.cols || "이전 집계 기준"]);
        rows.push(["요약표", "값", summary?.value || "이전 집계 기준"]);
        rows.push(["요약표", "표 형식", (summary?.table_format || "표").replace(/\s+·\s+/g, ", ")]);
        if (summary?.date_format) rows.push(["요약표", "일자 형식", summary.date_format]);
        if (summary?.sort) rows.push(["요약표", "정렬", summary.sort]);
        rows.push(["요약표", "표 열", headers + (table.columns.length > 12 ? ` 외 ${table.columns.length - 12}개` : "")]);
        rows.push(["요약표", "테두리", tableBorders === "all" ? "모든 테두리" : "기본"]);
        if (result.hide_index) rows.push(["요약표", "인덱스", "숨김"]);
    }
    if (image && Array.isArray(settings)) {
        for (const [label, value] of settings) {
            const formatted = /(?:X축|Y축|값 레이블|데이터 표시|범례)$/.test(label)
                ? String(value).replace(/\s+·\s+/g, ", ")
                : value;
            rows.push(["차트", label, formatted]);
        }
    }
    return rows.map(([section, label, value]) => [section, label, singleLine(value)]);
}
function publishResult(publish, request, message) {
    if (!message.warning && !message.error) {
        publish({id: request.id, rows: settingRows(message.result, request.table_borders)});
    }
}
function settingsText(rows) {
    let section;
    const lines = [];
    for (const [group, label, value] of rows) {
        if (section !== group) {
            if (section) lines.push("");
            lines.push("[" + group + "]");
            section = group;
        }
        lines.push(label + ": " + value);
    }
    return lines.join("\n");
}
async function copySettings(value) {
    // Try the synchronous copy path while the click still has browser activation.
    const field = document.createElement("textarea");
    field.value = value;
    field.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
    document.body.append(field);
    try {
        field.focus({preventScroll: true});
        field.select();
        if (document.execCommand("copy")) return true;
    } catch {
        // Some browser settings allow only the modern Clipboard API.
    } finally {
        field.remove();
    }
    try {
        await navigator.clipboard.writeText(value);
        return true;
    } catch {
        return false;
    }
}
function showStatisticsResult(target, message, tableBorders) {
    target.replaceChildren();
    if (message.error) {
        target.setAttribute("role", "alert");
        target.textContent = message.error;
        return;
    }
    target.removeAttribute("role");
    const {table, image, note, verified} = message.result;
    const text = (parent, tag, value) => {
        const element = document.createElement(tag);
        element.textContent = value;
        parent.append(element);
        return element;
    };
    if (table) {
        const scroll = document.createElement("div");
        scroll.style.overflowX = "auto";
        const grid = document.createElement("table");
        if (tableBorders === "all") grid.setAttribute("data-table-borders", "all");
        grid.style.cssText = "width:100%;border-collapse:collapse";
        const header = grid.createTHead().insertRow();
        const format = new Intl.NumberFormat("ko-KR", {maximumFractionDigits: 6});
        for (const name of table.columns) text(header, "th", name).scope = "col";
        const body = grid.createTBody();
        for (const values of table.data) {
            const row = body.insertRow();
            for (const value of values) {
                const numeric = typeof value === "number";
                const cell = text(row, "td", numeric ? format.format(value) : (value ?? "—"));
                if (numeric) cell.style.textAlign = "right";
            }
        }
        scroll.append(grid);
        target.append(scroll);
    }
    if (image) {
        const img = document.createElement("img");
        img.alt = "분석 차트";
        img.style.cssText = "display:block;max-width:100%;margin:1rem auto";
        img.src = "data:image/png;base64," + image;
        target.append(img);
    }
    const rows = settingRows(message.result, tableBorders);
    if (rows.length) {
        const section = document.createElement("section");
        section.setAttribute("aria-label", "요약표·차트 설정");
        const heading = document.createElement("div");
        heading.className = "statistics-settings-heading";
        text(heading, "strong", "요약표·차트 설정");
        const actions = document.createElement("span");
        actions.className = "statistics-settings-actions";
        const status = text(actions, "span", "");
        status.setAttribute("role", "status");
        const copy = document.createElement("button");
        copy.type = "button";
        copy.className = "statistics-settings-copy";
        copy.setAttribute("aria-label", "요약표·차트 설정 복사");
        copy.title = "설정 복사";
        const icon = text(copy, "span", "⧉");
        icon.className = "statistics-settings-copy-icon";
        icon.setAttribute("aria-hidden", "true");
        text(copy, "span", "복사");
        actions.append(copy);
        heading.append(actions);
        section.append(heading);
        const value = settingsText(rows);
        text(section, "pre", value);
        copy.addEventListener("click", async () => {
            status.textContent = "";
            const copied = await copySettings(value);
            copy.focus({preventScroll: true});
            status.textContent = copied ? "복사됨" : "텍스트를 선택해 복사해 주세요.";
        });
        target.append(section);
    }
    if (verified?.length) text(target, "p", "검증 확인: " + verified.join(", "));
    if (note) text(target, "p", note);
    if (message.warning) text(target, "p", message.warning).setAttribute("role", "alert");
}
"""


def analysis_request(sheet_token, code, *, table_borders=None, redraw=False, summary=None, hide_index=False, checks=None):
    imports = {
        module.partition(".")[0]
        for node in ast.walk(ast.parse(code))
        for module in (
            [alias.name for alias in node.names] if isinstance(node, ast.Import)
            else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level
            else []
        )
    }
    return {
        "id": uuid.uuid4().hex,
        "sheet_token": sheet_token,
        "code": code,
        "table_borders": table_borders,
        "redraw": redraw,
        "summary": summary,
        "hide_index": hide_index,
        "checks": checks,
        "needs_wordcloud": "wordcloud" in imports,
        "bridge": BRIDGE,
    }


@st.cache_data
def chart_frame(frame_source):
    font_path = Path(__file__).with_name("NanumGothic-Regular.ttf")
    font = base64.b64encode(font_path.read_bytes()).decode("ascii") if font_path.is_file() else ""
    return base64.b64encode(frame_source.replace("__STATISTICS_KOREAN_FONT__", font).encode()).decode("ascii")


# Use separate, stable Streamlit elements so changing the workbook reuses the font.
DECODE = "value => new TextDecoder().decode(Uint8Array.from(atob(value), c => c.charCodeAt(0)))"


def preload_analysis():
    st.html(f"""<script>(() => {{
        {MOUNT_FRAME}
        const decode = {DECODE};
        mountStatisticsFrame(decode("{chart_frame(FRAME)}"));
    }})();</script>""", unsafe_allow_javascript=True)


def prepare_analysis(sheet_token, df):
    # Older open sessions stored plain JSON under the same workbook digest.
    cache_key = ("gzip-table-v1", sheet_token)
    if st.session_state.get("prepared_token") != cache_key:
        sheet = df.to_json(orient="table", date_format="iso", index=False, double_precision=15)
        st.session_state.prepared_sheet = base64.b64encode(gzip.compress(sheet.encode(), compresslevel=1, mtime=0)).decode("ascii")
        st.session_state.prepared_token = cache_key
    st.html(f"""<script>(() => {{
        const token = "{sheet_token}";
        function prepare() {{
            const channel = window.statisticsAnalysisFrame;
            if (channel.protocol !== 2) {{
                window.addEventListener("statistics-frame-ready", prepare, {{once: true}});
                return;
            }}
            if (channel.token === token) return;
            const sheet = {{token, dataset: "{st.session_state.prepared_sheet}"}};
            channel.token = token;
            channel.current = null;
            channel.lastResult = null;
            channel.waiting = null;
            channel.sheet = sheet;
            if (channel.connected) channel.frame.contentWindow.postMessage({{statisticsSheet: sheet}}, "*");
            window.dispatchEvent(new Event("statistics-sheet-ready"));
        }}
        if (window.statisticsAnalysisFrame?.frame.isConnected) prepare();
        else window.addEventListener("statistics-frame-ready", prepare, {{once: true}});
    }})();</script>""", unsafe_allow_javascript=True)


def clear_analysis():
    st.session_state.pop("prepared_sheet", None)
    st.session_state.pop("prepared_token", None)
    st.html("""<script>(() => {
        const channel = window.statisticsAnalysisFrame;
        if (!channel) return;
        channel.token = null;
        channel.sheet = channel.waiting = channel.current = channel.lastResult = null;
        if (channel.connected) channel.frame.contentWindow.postMessage({statisticsSheet: {token: null}}, "*");
    })();</script>""", unsafe_allow_javascript=True)


analysis_view = st.components.v2.component(
    "statistics_analysis_view",
    html='<div data-statistics-output aria-live="polite"></div>',
    css="""
        [data-statistics-output] th, [data-statistics-output] td {
            padding: 0.4rem 0.6rem;
            white-space: nowrap;
            border-bottom: 1px solid rgba(128,128,128,.25);
        }
        [data-statistics-output] [data-table-borders="all"],
        [data-statistics-output] [data-table-borders="all"] th,
        [data-statistics-output] [data-table-borders="all"] td {
            border: 1px solid rgba(128,128,128,.45);
        }
        .statistics-settings-heading, .statistics-settings-actions {
            display: flex;
            align-items: center;
            gap: .45rem;
        }
        .statistics-settings-heading { justify-content: space-between; }
        .statistics-settings-actions { font-size: .8rem; }
        .statistics-settings-copy {
            display: inline-flex;
            align-items: center;
            gap: .3rem;
            flex-shrink: 0;
            min-height: 1.75rem;
            padding: 0 .5rem;
            background: var(--st-background-color, Canvas);
            color: var(--st-text-color, CanvasText);
            border: 1px solid currentColor;
            border-radius: .25rem;
            font: inherit;
            white-space: nowrap;
            cursor: pointer;
        }
        .statistics-settings-copy:hover { background: var(--st-secondary-background-color, ButtonFace); }
        .statistics-settings-copy-icon { font-size: 1rem; line-height: 1; }
        [data-statistics-output] section pre {
            margin: .25rem 0 .75rem;
            padding: .55rem .75rem;
            background: var(--st-secondary-background-color, rgba(128,128,128,.08));
            border-radius: .3rem;
            line-height: 1.35;
            font-size: .875rem;
            white-space: pre-wrap;
            overflow-wrap: anywhere;
            user-select: text;
        }
    """,
    js=VIEW + """
        export default function({data, parentElement, setStateValue}) {
            const target = parentElement.querySelector("[data-statistics-output]");
            target.dataset.requestId = data.id;
            const publish = snapshot => {
                if (target.dataset.publishedId === snapshot.id) return;
                target.dataset.publishedId = snapshot.id;
                setStateValue("snapshot", snapshot);
            };
            mountStatisticsResult(target, data, publish);
        }
    """,
)


def show_analysis(request):
    analysis_view(data=request, key="statistics_result", on_snapshot_change=lambda: None)
