import streamlit as st


@st.cache_resource
def _summary_select():
    return st.components.v2.component(
        "analysis_summary_select_aligned",
        html='<label><span></span><select></select></label>',
        css='''
            label {
                display:grid;grid-template-columns:var(--summary-label-width,max-content) minmax(0,1fr);
                align-items:center;gap:6px;font-size:12px;
                color:var(--st-text-color,#24334a);
            }
            select {
                width:100%;min-width:0;height:28px;box-sizing:border-box;
                font:inherit;border:1px solid var(--st-border-color,#dedad7);border-radius:0;
                padding:0 6px;background:var(--st-secondary-background-color,#f7f6f5);color:inherit;
            }
            select:enabled {
                border-color:var(--summary-active-border,#536780);
                box-shadow:inset 0 0 0 1px var(--summary-active-border,#536780);
            }
            select:disabled {color:var(--st-disabled-text-color,#666);opacity:.6;}
        ''',
        js='''
            export default function({parentElement, data, setTriggerValue}) {
                const select = parentElement.querySelector('select');
                parentElement.querySelector('span').textContent = data.label;
                const options = data.options.map(([value, label, disabled]) => {
                    const option = new Option(label, value);
                    option.disabled = disabled;
                    return option;
                });
                select.replaceChildren(...options);
                select.value = data.value;
                select.disabled = data.disabled;
                select.onchange = () => setTriggerValue('selection', select.value);
            }
        ''',
    )


def show_summary_select(label, options, value, key, *, disabled=False, state_key=None):
    allowed = {value for value, _, disabled_option in options if not disabled_option}

    def apply_selection():
        selection = st.session_state.get(key, {}).get("selection")
        if not disabled and state_key is not None and isinstance(selection, str) and selection in allowed:
            st.session_state[state_key] = selection

    _summary_select()(
        data={"label": label, "options": options, "value": value, "disabled": disabled},
        key=key, on_selection_change=apply_selection,
    )
