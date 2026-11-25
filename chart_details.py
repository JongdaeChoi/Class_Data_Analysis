import re
from dataclasses import dataclass

import numpy as np
import pandas as pd
import plotly.graph_objects as go


SCREEN_DPI = 96
MAX_VALUE_LABELS = 100
FONTS = {
    "기본": "Malgun Gothic, Arial, sans-serif",
    "명조": "Batang, Georgia, serif",
    "고정폭": "Consolas, Malgun Gothic, monospace",
}
PALETTES = {
    "파랑 · 주황": ("#1766bd", "#a84417", "#308557", "#935bb5", "#a67914", "#367a8c"),
    "보라 · 청록": ("#7333ad", "#126b64", "#cf6679", "#9a790c", "#4d76af", "#89533f"),
    "회색 계열": ("#282e3b", "#657287", "#8a97a8", "#52555a", "#b2b9c2", "#394c5e"),
}
COLORMAPS = ("Blues", "Viridis", "Magma")
LEGEND_POSITIONS = ("아래", "오른쪽", "숨김")
AXIS_TOKENS = re.compile(r"%\{([xy])(?=[}:|])")
DATE_TICK_FORMATS = {"yyyy-mm-dd": "%Y-%m-%d", "mm-dd": "%m-%d", "dd": "%d"}


@dataclass(frozen=True)
class ChartDetails:
    width: float = 8.0
    height: float = 4.5
    dpi: int = 300
    title_font: str = "기본"
    title_size: int = 18
    x_font: str = "기본"
    x_size: int = 13
    y_font: str = "기본"
    y_size: int = 13
    alpha: int = 100
    palette: str = "파랑 · 주황"
    colormap: str = "Blues"
    labels: str = "above"
    legend: str = "아래"
    swapped: bool = False

    @property
    def pixel_size(self):
        return round(self.width * self.dpi), round(self.height * self.dpi)


def has_color_scale(figure):
    return any(trace.type == "heatmap" or uses_coloraxis(trace) for trace in figure.data)


def uses_coloraxis(trace):
    return trace.type in ("scatter", "scattergl") and trace.marker.coloraxis is not None


def swap_axes(figure):
    x_axis = figure.layout.xaxis.to_plotly_json()
    y_axis = figure.layout.yaxis.to_plotly_json()
    figure.layout.xaxis = {**y_axis, "anchor": "y"}
    figure.layout.yaxis = {**x_axis, "anchor": "x"}
    for trace in figure.data:
        trace.x, trace.y = trace.y, trace.x
        if trace.type == "bar":
            trace.orientation = "h"
        if trace.type == "heatmap":
            trace.z = np.asarray(trace.z).T
        if isinstance(trace.hovertemplate, str):
            trace.hovertemplate = AXIS_TOKENS.sub(
                lambda match: "%{" + ("y" if match[1] == "x" else "x"), trace.hovertemplate,
            )


def set_value_labels(trace, position, swapped):
    if trace.type == "heatmap":
        trace.text = [
            [f"{value:,.4f}".rstrip("0").rstrip(".") if np.isfinite(value) else "" for value in row]
            for row in np.asarray(trace.z, dtype=float)
        ]
        trace.texttemplate = "%{text}"
    elif trace.type == "pie":
        trace.textinfo = "value"
        trace.textposition = "inside" if position == "center" else "outside"
    else:
        trace.text = trace.x if swapped else trace.y
        if trace.type == "bar":
            trace.texttemplate = "%{text:,.4~f}"
            trace.textposition = "inside" if position == "center" else "outside"
            trace.cliponaxis = False
        else:
            trace.textposition = "middle center" if position == "center" else "top center"
            trace.mode = f"{trace.mode or 'markers'}+text"
            if trace.type == "scatter":
                trace.cliponaxis = False


def format_date_axes(figure, date_formats):
    for axis in (*figure.select_xaxes(), *figure.select_yaxes()):
        date_format = DATE_TICK_FORMATS.get(date_formats.get(axis.title.text))
        if date_format is None:
            continue
        if axis.type != "category":
            axis.update(tickformat=date_format, hoverformat=date_format)
            continue

        axis_id = axis.plotly_name.replace("axis", "")
        coord = axis_id[0]
        labels = {}
        for trace in figure.data:
            values = getattr(trace, coord, None)
            if values is None or (getattr(trace, axis.plotly_name[:5], None) or coord) != axis_id:
                continue
            for value in values:
                date = pd.Timestamp(value)
                if pd.notna(date):
                    labels[str(value)] = date.strftime(date_format)
        axis.update(tickmode="array", tickvals=list(labels), ticktext=list(labels.values()))


def style_chart(base, title, details, date_formats=None):
    figure = go.Figure(base)
    axis_chart = all(trace.type != "pie" for trace in figure.data)
    if axis_chart and date_formats:
        format_date_axes(figure, date_formats)
    swapped = axis_chart and details.swapped
    if swapped:
        swap_axes(figure)

    below = details.legend == "아래"
    visible = details.legend != "숨김"
    palette = PALETTES[details.palette]
    label_count = sum(np.size(trace.z if trace.type == "heatmap" else
                              trace.values if trace.type == "pie" else trace.x) for trace in figure.data)
    crowded = details.labels != "off" and label_count > MAX_VALUE_LABELS
    show_labels = details.labels != "off" and not crowded
    colorbar = {"orientation": "h", "x": 0.5, "xanchor": "center", "y": -0.22, "yanchor": "top"} if below else {"orientation": "v"}
    for index, trace in enumerate(figure.data):
        trace.opacity = details.alpha / 100
        color = palette[index % len(palette)]
        if trace.type == "heatmap":
            trace.update(colorscale=details.colormap, showscale=visible, colorbar=colorbar)
        elif trace.type == "pie":
            trace.marker.colors = [palette[i % len(palette)] for i in range(len(trace.values))]
            trace.textinfo = "none"
        elif uses_coloraxis(trace):
            figure.update_coloraxes(colorscale=details.colormap, showscale=visible, colorbar=colorbar)
        else:
            trace.marker.color = color
            if trace.type in ("scatter", "scattergl"):
                trace.line.color = color
        if show_labels:
            set_value_labels(trace, details.labels, swapped)

    shows_legend = visible and figure.layout.showlegend is not False
    figure.update_layout(
        title={"text": title, "font": {"family": FONTS[details.title_font], "size": details.title_size}, "x": 0.5},
        margin={"t": 64, "b": 105 if below and visible else 58},
        showlegend=shows_legend,
        legend={"orientation": "h", "x": 0.5, "xanchor": "center", "y": -0.22, "yanchor": "top"}
        if below else {"orientation": "v", "x": 1.02, "xanchor": "left", "y": 1, "yanchor": "top"},
    )
    if axis_chart:
        figure.update_xaxes(title_font={"family": FONTS[details.x_font], "size": details.x_size})
        figure.update_yaxes(title_font={"family": FONTS[details.y_font], "size": details.y_size})
    return figure, crowded


def png_config(details):
    return {
        "format": "png", "filename": "분석결과-차트",
        "width": round(details.width * SCREEN_DPI), "height": round(details.height * SCREEN_DPI),
        "scale": details.dpi / SCREEN_DPI,
    }
