import streamlit as st


@st.cache_resource
def _summary_column_checks():
    return st.components.v2.component(
        "analysis_summary_column_checks_v2",
        html='<div class="columns" role="group" aria-label="분석에 사용할 열"></div>',
        css="""
            .columns {
                display:flex; flex-wrap:wrap; align-items:center; gap:4px; box-sizing:border-box;
                min-height:28px; padding:2px 5px; font-size:12px;
                border:1px solid var(--st-border-color,#dedad7); background:#f7f6f5;
            }
            .columns:has(input:enabled) {
                border-color:var(--summary-active-border,#536780);
                box-shadow:inset 0 0 0 1px var(--summary-active-border,#536780);
            }
            label {
                display:inline-flex; align-items:center; gap:4px; min-height:22px; max-width:100%;
                box-sizing:border-box; padding:0 6px; border:1px solid #dedad7;
                background:white; color:#23334a; cursor:pointer;
            }
            label span { overflow-wrap:anywhere; }
            input { flex:none; width:13px; height:13px; margin:0; accent-color:#0059e6; }
            label:has(input:checked) { background:#0059e6; border-color:transparent; color:white; }
            label:has(input:disabled) { opacity:.55; cursor:default; }
            label[draggable=true] { cursor:grab; }
            label[data-drop=before] { box-shadow:inset 3px 0 #112c61; }
            label[data-drop=after] { box-shadow:inset -3px 0 #112c61; }
        """,
        js="""
            export default function({data, parentElement, setTriggerValue}) {
                const rail = parentElement.querySelector('.columns');
                const active = rail.getRootNode().activeElement;
                const focused = rail.contains(active) ? active.dataset.column : undefined;
                let selected = [...data.selected];
                const inputs = new Map();
                let all, dragged;
                function apply() {
                    refresh();
                    setTriggerValue('selection', selected);
                }
                function refresh() {
                    const full = data.limit !== null && selected.length >= data.limit;
                    const order = [...selected, ...data.options.filter(column => !selected.includes(column))];
                    const current = rail.getRootNode().activeElement;
                    let next = all ? all.parentElement.nextElementSibling : rail.firstElementChild;
                    for (const column of order) {
                        const input = inputs.get(column);
                        const label = input.parentElement;
                        input.checked = selected.includes(column);
                        input.disabled = data.disabled || (full && !input.checked);
                        label.draggable = !data.disabled && input.checked && selected.length > 1;
                        label.title = input.disabled && !data.disabled ? '그룹 기준은 최대 3개까지 선택할 수 있습니다.'
                            : label.draggable ? '드래그해 열 순서 변경' : '';
                        if (label === next) next = next.nextElementSibling;
                        else rail.insertBefore(label, next);
                    }
                    if (rail.contains(current)) current.focus({preventScroll:true});
                    if (all) {
                        all.checked = selected.length === data.options.length;
                        all.indeterminate = selected.length > 0 && !all.checked;
                    }
                }
                function checkbox(name, id, change) {
                    const label = document.createElement('label');
                    const input = document.createElement('input');
                    input.type = 'checkbox';
                    input.dataset.column = id;
                    input.onchange = () => {
                        change(input.checked);
                        apply();
                    };
                    const text = document.createElement('span');
                    text.textContent = name;
                    label.append(input, text);
                    rail.append(label);
                    return input;
                }
                rail.replaceChildren();
                if (data.selectAll && data.options.length) {
                    all = checkbox('전체 선택', 'all', checked => {selected = checked ? [...data.options] : [];});
                }
                for (const [index, column] of data.options.entries()) {
                    const input = checkbox(column, String(index), checked => {
                        selected = checked ? [...selected, column] : selected.filter(name => name !== column);
                    });
                    inputs.set(column, input);
                    const label = input.parentElement;
                    const dropSide = event => {
                        const rect = label.getBoundingClientRect();
                        return event.clientX >= rect.left + rect.width / 2 ? 'after' : 'before';
                    };
                    label.ondragstart = event => {
                        if (!label.draggable) return;
                        dragged = column;
                        event.dataTransfer.setData('text/plain', column);
                        event.dataTransfer.effectAllowed = 'move';
                    };
                    label.ondragover = event => {
                        if (dragged === undefined || dragged === column || !input.checked) return;
                        event.preventDefault();
                        event.dataTransfer.dropEffect = 'move';
                        label.dataset.drop = dropSide(event);
                    };
                    label.ondragleave = () => {delete label.dataset.drop;};
                    label.ondrop = event => {
                        delete label.dataset.drop;
                        if (dragged === undefined || dragged === column || !input.checked) return;
                        event.preventDefault();
                        const next = selected.filter(name => name !== dragged);
                        next.splice(next.indexOf(column) + Number(dropSide(event) === 'after'), 0, dragged);
                        dragged = undefined;
                        if (!next.every((name, index) => name === selected[index])) {
                            selected = next;
                            apply();
                        }
                    };
                    label.ondragend = () => {
                        dragged = undefined;
                        rail.querySelector('[data-drop]')?.removeAttribute('data-drop');
                    };
                }
                refresh();
                if (focused !== undefined) rail.querySelector('input[data-column="' + focused + '"]')?.focus({preventScroll:true});
            }
        """,
    )


def show_summary_column_checks(options, selected, selection_key, *, key, limit=None, select_all=False, disabled=False):
    allowed = set(options)

    def apply_selection():
        values = st.session_state.get(key, {}).get("selection")
        if not disabled and isinstance(values, list):
            st.session_state[selection_key] = list(dict.fromkeys(
                value for value in values if isinstance(value, str) and value in allowed
            ))[:limit]

    _summary_column_checks()(
        data={"options": options, "selected": selected, "limit": limit, "selectAll": select_all,
              "disabled": disabled},
        key=key, on_selection_change=apply_selection,
    )
