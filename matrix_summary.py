from dataclasses import dataclass

import numpy as np
import pandas as pd
import streamlit as st

from analysis import AnalysisResult


@dataclass(frozen=True)
class MatrixSpec:
    kind: str
    columns: tuple[str, ...]
    unit: str = "건수"

    @property
    def mode(self):
        return "크로스탭" if self.kind == "크로스탭" else "상관계수"


def matrix_summary(frame, spec):
    data = frame.loc[:, list(spec.columns)].replace([np.inf, -np.inf], np.nan)
    if spec.kind == "열 간 상관":
        result = data.corr(method="pearson", min_periods=2)
        result.index.name = "항목"
        return AnalysisResult(result, None, int(data.notna().any(axis=1).sum()))

    data = data.replace(r"^\s*$", np.nan, regex=True).dropna()
    left, right = spec.columns
    counts = pd.crosstab(data[left], data[right])
    if counts.empty:
        return AnalysisResult(counts, None, 0, "두 열에 모두 값이 있는 행이 없습니다.")
    n = len(data)
    if spec.kind == "고유값 간 연관":
        values = counts.to_numpy(dtype=float)
        r = values.sum(axis=1, keepdims=True)
        c = values.sum(axis=0, keepdims=True)
        denom = np.sqrt(r * (n - r) * c * (n - c))
        result = counts.copy().astype(float)
        result.iloc[:, :] = np.divide(n * values - r * c, denom,
                                      out=np.full_like(values, np.nan), where=denom > 0)
    else:
        total = "합계"
        while total in counts.columns or total in counts.index:
            total += " (전체)"
        result = counts.copy()
        result[total] = counts.sum(axis=1)
        result.loc[total] = result.sum()
        if spec.unit == "행 %":
            result = result.div(result[total], axis=0) * 100
        elif spec.unit == "열 %":
            result = result.div(result.loc[total], axis=1) * 100
    result.index.name = f"{left} ＼ {right}"
    return AnalysisResult(result, None, n)


def show_matrix(table, spec):
    def label(value):
        return value.strftime("%Y-%m-%d") if isinstance(value, pd.Timestamp) else str(value)

    display = table.copy()
    display.index = display.index.map(label)
    headers = [label(value) for value in display.columns]
    display.columns = [f"matrix_{i}" for i in range(len(headers))]
    config = {name: st.column_config.Column(title) for name, title in zip(display.columns, headers)}
    config["_index"] = st.column_config.TextColumn(table.index.name, pinned=True)
    pattern = "{:,.0f}" if spec.unit == "건수" else "{:.1f}%"
    style = display.style.set_properties(color="#000000")
    if spec.mode == "상관계수":
        pattern = "{:.2f}"
        def shade(value):
            if pd.isna(value):
                return ""
            base = (198, 95, 25) if value < 0 else (23, 100, 190)
            alpha = min(abs(value), 1) * 0.32
            color = tuple(round(255 + (v - 255) * alpha) for v in base)
            return "background-color: #%02x%02x%02x" % color
        style = style.map(shade)
    st.dataframe(style.format(pattern, na_rep="—"), column_config=config, width="stretch", hide_index=False)
