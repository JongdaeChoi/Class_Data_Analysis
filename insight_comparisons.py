"""Compute short, verifiable comparisons from the currently displayed result."""

import math
import re
from datetime import date, datetime

import numpy as np
import pandas as pd

from workbook import column_kind


CLOCK_HOUR = r"^(?:(?:스캔|방문|입장|퇴장|도착|출발|발생|접속|등록)?시간|.*시각|시|hour|hour[ _]of[ _]day)$"


def scalar(value):
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat().removesuffix("T00:00:00")
    if isinstance(value, np.generic):
        return value.item()
    return value


def number(value):
    return f"{int(value):,}" if value == int(value) else f"{value:,.12g}"


def candidate(claim, columns, rows, unit, visual="table"):
    return dict(claim=claim, columns=list(columns), rows=[[scalar(v) for v in row] for row in rows],
                unit=unit, visual=visual)


def label(row, keys, labels):
    parts = []
    for key in keys:
        value, name = row[key], labels[key]
        if isinstance(value, (datetime, date)):
            parts.append(f"{value.year}년 {value.month}월 {value.day}일")
        elif re.search(CLOCK_HOUR, str(name).strip(), re.I) and isinstance(value, (int, float, np.number)):
            parts.append(f"{number(value)}시")
        else:
            parts.append(f"{name} {scalar(value)}")
    return " · ".join(parts)


def time_axis(table, keys, labels, chart):
    # Only treat genuine dates or explicitly identified hourly columns as elapsed time.
    first = chart.get("X축 기준") or chart.get("X축")
    prioritized = sorted(keys, key=lambda key: (labels[key] != first, column_kind(table[key]) == "날짜"))
    for key in prioritized:
        series = table[key]
        if column_kind(series) == "날짜":
            if series.dt.normalize().eq(series).all():
                return key, pd.Timedelta(days=1)
        elif column_kind(series) == "숫자" and series.mod(1).eq(0).all():
            name = str(labels[key]).strip()
            for expression, low, high in (
                (CLOCK_HOUR, 0, 23), (r"(?:년도|연도|year)$", 1, 9999),
                (r"^(?:월|month)$", 1, 12), (r"(?:분기|quarter)$", 1, 4)
            ):
                if re.search(expression, name, re.I) and series.between(low, high).all():
                    return key, 1
    return None, None


def ordered_comparisons(table, keys, labels, measure, chart):
    axis, step = time_axis(table, keys, labels, chart)
    if axis is None:
        return []
    others = [key for key in keys if key != axis]
    ordered = table.sort_values(axis, kind="stable").copy()
    shifted = ordered.groupby(others, observed=True, sort=False) if others else ordered
    ordered["previous"] = shifted[axis].shift()
    ordered["before"] = shifted["value"].shift()
    deltas = ordered[axis] - ordered["previous"]
    trend = []
    if not others:
        # Select a local monotonic window even when the underlying timeline is long.
        ordered = ordered.reset_index(drop=True)
        deltas = ordered[axis] - ordered["previous"]
        differences = ordered["value"].diff().where(deltas.eq(step))
        best_window = None
        for steps in (2, 3):
            window = differences.rolling(steps)
            move = window.sum().where(window.min().gt(0) | window.max().lt(0)).dropna()
            if not move.empty:
                end = move.abs().idxmax()
                if best_window is None or abs(move[end]) >= best_window[0]:
                    best_window = abs(move[end]), end - steps, end
        if best_window:
            _, start_index, end = best_window
            segment = ordered.iloc[start_index:end + 1]
            first, last = segment.iloc[0], segment.iloc[-1]
            direction = "증가" if last["value"] > first["value"] else "감소"
            claim = (f"{labels[axis]} {scalar(first[axis])}부터 {scalar(last[axis])}까지 {measure} 값이 "
                     f"{number(first['value'])}에서 {number(last['value'])}까지 연속 {direction}했습니다.")
            trend = [candidate(claim, [labels[axis], measure], segment[[axis, "value"]].itertuples(index=False,
                               name=None), measure, "line")]
            if len(segment) == len(ordered):
                return trend
    changes = ordered.loc[deltas.eq(step)].copy()
    changes["delta"] = changes["value"] - changes["before"]
    changes = changes.loc[np.isfinite(changes.delta) & changes.delta.ne(0)]
    if changes.empty:
        return []
    changes["magnitude"] = changes.delta.abs()
    changes["direction"] = changes.delta.gt(0)
    # For a repeated finding, rank intervals by the smaller of their two largest
    # changes. A single large change cannot dominate the repeated-pattern score.
    ranked = changes.sort_values("magnitude", ascending=False, kind="stable")
    intervals = [axis, "direction"]
    seconds = ranked.groupby(intervals, sort=False, observed=True).cumcount().eq(1)
    focus = ranked.loc[seconds].iloc[0] if seconds.any() else ranked.iloc[0]
    selected = ranked.loc[ranked[axis].eq(focus[axis]) & ranked.direction.eq(focus.direction)].head(2)
    if others:
        selected = selected.sort_values(others, kind="stable")
    direction = "증가" if focus.direction else "감소"
    start = focus[axis] - step
    is_hour = step == 1 and re.search(CLOCK_HOUR, str(labels[axis]).strip(), re.I)
    start_label = f"{int(start)}시" if is_hour else str(scalar(start))
    end_label = f"{int(focus[axis])}시" if is_hour else str(scalar(focus[axis]))
    span = f"{start_label}에서 {end_label} 사이" if is_hour else f"{labels[axis]} {start_label}부터 {end_label}까지"
    parts, rows = [], []
    for _, row in selected.iterrows():
        group = label(row, others, labels)
        if len(others) == 1 and column_kind(table[others[0]]) == "날짜" and table[others[0]].dt.year.nunique() == 1:
            stamp = row[others[0]]
            group = f"{stamp.month}월 {stamp.day}일"
        suffix = "건" if measure == "건수" else ""
        parts.append((group + "에는 " if group else "") + number(row.magnitude) + suffix)
        rows.append([*(row[key] for key in others), scalar(row.before), scalar(row.value), scalar(row.magnitude)])
    metric = "건수가" if measure == "건수" else f"{measure} 값이"
    claim = f"{span} {metric} " + ", ".join(parts) + f" {direction}했습니다."
    columns = [*(labels[key] for key in others), f"{start_label} {measure}", f"{end_label} {measure}", f"{direction}량"]
    return [*trend, candidate(claim, columns, rows, measure)]


def grouped_comparisons(summary, groups, aggregation, chart):
    measure = summary.columns[-1]
    keys = list(range(len(groups)))
    labels = dict(zip(keys, groups))
    table = summary[[*groups, measure]].copy()
    table.columns = [*keys, "value"]
    table = table.loc[np.isfinite(table.value)].reset_index(drop=True)
    if table.empty:
        return []
    findings = ordered_comparisons(table, keys, labels, measure, chart)
    ranked = table.nlargest(2, "value")
    first = ranked.iloc[0]
    rows = ranked[[*keys, "value"]].itertuples(index=False, name=None)
    if len(ranked) == 2:
        second = ranked.iloc[1]
        gap = first.value - second.value
        suffix = "건" if aggregation == "건수" else ""
        if gap == 0:
            claim = (f"{label(first, keys, labels)} 및 {label(second, keys, labels)}의 {measure} 값은 "
                     f"{number(first.value)}로 공동 최댓값입니다.")
        else:
            claim = (f"{measure} 최댓값은 {label(first, keys, labels)}의 {number(first.value)}{suffix}이며, "
                     f"{label(second, keys, labels)}의 {number(second.value)}{suffix}보다 {number(gap)}{suffix} 높습니다.")
    else:
        claim = f"{label(first, keys, labels)}의 {measure} 값은 {number(first.value)}입니다."
    findings.append(candidate(claim, [*groups, measure], rows, measure, "table" if len(ranked) > 1 else "text"))
    if len(keys) == 2:
        axis_name = chart.get("X축 기준") or chart.get("X축")
        axis = groups.index(axis_name) if axis_name in groups else 0
        peer = 1 - axis
        same_axis = table.groupby(axis, observed=True, sort=False).value
        spread = same_axis.max() - same_axis.min()
        if spread.max() > 0:
            at = spread.idxmax()
            values = table.loc[table[axis].eq(at)].sort_values("value", kind="stable")
            high, low = values.iloc[-1], values.iloc[0]
            suffix = "건" if aggregation == "건수" else ""
            claim = (f"{label(high, [axis], labels)}에서 {labels[peer]} 간 {measure} 격차가 "
                     f"{number(spread.max())}{suffix}로 가장 컸습니다 "
                     f"({label(high, [peer], labels)} {number(high.value)}{suffix}, "
                     f"{label(low, [peer], labels)} {number(low.value)}{suffix}).")
            findings.append(candidate(claim, [labels[peer], measure],
                                      [[high[peer], high.value], [low[peer], low.value]], measure))
        clock = next((key for key in keys if re.search(CLOCK_HOUR, str(labels[key]).strip(), re.I)
                      and column_kind(table[key]) == "숫자" and table[key].between(0, 23).all()
                      and table[key].mod(1).eq(0).all()), None)
        if clock is not None and column_kind(table[1 - clock]) == "날짜":
            day = 1 - clock
            peaks = table.loc[table.value.eq(table.groupby(day, observed=True).value.transform("max"))]
            unique_peaks = peaks.loc[~peaks[day].duplicated(keep=False)].sort_values(day)
            if unique_peaks[clock].nunique() > 1:
                evidence = unique_peaks.drop_duplicates(clock).head(4)
                parts = []
                for _, point in evidence.iterrows():
                    stamp = point[day]
                    date_label = f"{stamp.month}월 {stamp.day}일"
                    if evidence[day].dt.year.nunique() > 1:
                        date_label = f"{stamp.year}년 {date_label}"
                    parts.append(f"{date_label} {int(point[clock])}시")
                claim = f"날짜별 {measure} 최댓값을 기록한 시각은 " + ", ".join(parts) + "로 달랐습니다."
                findings.append(candidate(claim, [labels[day], labels[clock], measure],
                                          evidence[[day, clock, "value"]].itertuples(index=False, name=None), measure))
    if aggregation in ("건수", "합계") and table.value.ge(0).all() and table.value.sum() > 0:
        total = table.value.sum()
        for key in keys:
            totals = table.groupby(key, observed=True, sort=False).value.sum().nlargest(4)
            if len(totals) < 2 or totals.iloc[0] == totals.iloc[1]:
                continue
            share = totals.iloc[0] / total * 100
            claim = (f"{labels[key]}별 {measure}에서 가장 큰 비중을 차지한 값은 {scalar(totals.index[0])}이며, "
                     f"전체 {number(total)} 중 {number(totals.iloc[0])}({share:.1f}%)입니다.")
            findings.append(candidate(claim, [labels[key], measure], totals.items(), measure, "bar"))
    return findings


def raw_comparisons(table, chart):
    x, y = chart.get("X축"), chart.get("Y축")
    if x in table and y in table and x != y and column_kind(table[y]) == "숫자":
        pairs = table[[x, y]].replace([np.inf, -np.inf], np.nan).dropna()
        if pairs.empty:
            return []
        if column_kind(pairs[x]) == "숫자" and pairs[x].nunique() > 1 and pairs[y].nunique() > 1:
            corr = pairs[x].corr(pairs[y])
            if math.isfinite(corr):
                return [candidate(f"{len(pairs):,}개 유효 좌표에서 {x}와 {y}의 피어슨 상관계수는 {corr:.2f}입니다.",
                                  ["유효 좌표 수", "피어슨 상관계수"], [[len(pairs), round(float(corr), 2)]],
                                  "상관계수", "text")]
        # For nominal raw coordinates, frequencies are sufficient. Avoid sending
        # individuals' labels from a raw sheet to the model.
        if column_kind(pairs[x]) == "텍스트/범주":
            counts = pairs.value_counts(sort=True)
            return [candidate(f"유효한 {len(pairs):,}행에는 서로 다른 {x}·{y} 조합이 {len(counts):,}개이며, "
                              f"가장 많이 겹친 조합에 {counts.iloc[0]:,}행이 있습니다.",
                              ["유효 행 수", "좌표 조합 수", "최대 중복 빈도"],
                              [[len(pairs), len(counts), counts.iloc[0]]], "행", "text")]
        counts = pairs.value_counts(sort=True)
        if counts.iloc[0] > 1:
            peak = counts.index[0]
            return [candidate(f"가장 많이 겹친 좌표({x} {scalar(peak[0])}, {y} {scalar(peak[1])})에는 "
                              f"유효한 {len(pairs):,}행 중 {counts.iloc[0]:,}행이 있습니다.",
                              [x, y, "겹친 행 수"], [(*coord, n) for coord, n in counts.head(3).items()], "행")]
    missing = table.isna().sum()
    if len(missing) and missing.max() > 0:
        name = missing.idxmax()
        return [candidate(f"{name} 열은 원본 {len(table):,}행 중 {missing[name]:,}행에서 값이 비어 있습니다.",
                          ["열", "빈 행 수", "전체 행 수"], [[name, int(missing[name]), len(table)]], "행", "text")]
    for name in table:
        if column_kind(table[name]) == "숫자":
            values = table[name].replace([np.inf, -np.inf], np.nan).dropna()
            if len(values):
                low, high = values.min(), values.max()
                return [candidate(f"유효한 {len(values):,}행에서 {name}의 최솟값은 {number(low)}, "
                                  f"최댓값은 {number(high)}입니다.", ["열", "최솟값", "최댓값"],
                                  [[name, low, high]], name, "text")]
    return []
