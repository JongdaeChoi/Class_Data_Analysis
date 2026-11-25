import json

import pandas as pd
import streamlit as st


DATE_FORMATS = {"yyyy-mm-dd": "%Y-%m-%d", "mm-dd": "%m-%d", "dd": "%d"}


@st.cache_resource
def _copy_component():
    return st.components.v2.component(
        "analysis_summary_clipboard",
        html='<button type="button">표 복사</button><output role="status"></output>',
        css="""
            :host { display: flex; align-items: center; gap: 8px; font-size: 12px; }
            button {
                height: 28px; padding: 0 10px; cursor: pointer; border-radius: 0;
                background: var(--st-background-color, white); color: var(--st-text-color, black);
                border: 1px solid var(--st-border-color, #c9c9c9); font: inherit;
            }
            button:focus-visible { outline: 2px solid var(--st-primary-color, #0059d6); }
        """,
        js=r"""
            export default function({data, parentElement}) {
                const button = parentElement.querySelector('button');
                const status = parentElement.querySelector('output');
                status.textContent = '';
                button.onclick = async () => {
                    status.textContent = '';
                    const table = document.createElement('table');
                    table.style.borderCollapse = 'collapse';
                    table.style.color = '#000';
                    const rows = [data.headers, ...JSON.parse(data.rows)];
                    rows.forEach((values, index) => {
                        const row = index === 0 ? table.createTHead().insertRow()
                            : (table.tBodies[0] || table.createTBody()).insertRow();
                        for (const value of values) {
                            const cell = document.createElement(index === 0 ? 'th' : 'td');
                            cell.textContent = value ?? '';
                            cell.style.cssText = 'border:0.5pt solid #000;padding:4px 8px;color:#000;font-weight:400;font-style:normal';
                            if (!/[\r\n]/.test(cell.textContent)) cell.style.whiteSpace = 'nowrap';
                            row.append(cell);
                        }
                    });
                    const plain = rows.map(row => row.map(value => {
                        const text = String(value ?? '');
                        return /[\t\r\n"]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
                    }).join('\t')).join('\n');
                    try {
                        if (navigator.clipboard?.write && window.ClipboardItem) {
                            await navigator.clipboard.write([new ClipboardItem({
                                'text/html': new Blob([table.outerHTML], {type: 'text/html'}),
                                'text/plain': new Blob([plain], {type: 'text/plain'}),
                            })]);
                        } else {
                            await navigator.clipboard.writeText(plain);
                        }
                    } catch {
                        status.textContent = '클립보드에 복사할 수 없습니다.';
                    }
                };
            }
        """,
    )


def _label(value):
    return value.strftime("%Y-%m-%d") if isinstance(value, pd.Timestamp) else str(value)


def show_copy_table(table, date_formats=None, *, matrix_spec=None):
    headers = [_label(column) for column in table.columns]
    if matrix_spec is not None:
        pattern = ("{:.2f}" if matrix_spec.mode == "상관계수"
                   else "{:,.0f}" if matrix_spec.unit == "건수" else "{:.1f}%")
        headers.insert(0, _label(table.index.name))
        rows = json.dumps([
            [_label(label), *("—" if pd.isna(value) else pattern.format(value) for value in values)]
            for label, *values in table.itertuples(name=None)
        ], ensure_ascii=False)
    else:
        display = table.copy(deep=False)
        for column, style in (date_formats or {}).items():
            if column in display and pd.api.types.is_datetime64_any_dtype(display[column]):
                display[column] = display[column].dt.strftime(DATE_FORMATS[style])
        rows = display.to_json(orient="values", date_format="iso", date_unit="s", double_precision=15)

    _copy_component()(data={"headers": headers, "rows": rows}, key="analysis-summary-copy")
