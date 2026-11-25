import streamlit as st


def workspace_columns():
    with st.container(key="analysis-workspace"):
        return split_columns("work", "작업 패널 너비 조절", 70, "excel-analysis.work-pane-ratio", collapsible=True)


def summary_chart_columns():
    with st.container(key="summary-chart-layout"):
        return split_columns("summary-chart", "요약표와 차트 너비 조절", 45, "excel-analysis.summary-chart-ratio")


def split_columns(name, label, ratio, storage_key, *, collapsible=False):
    left, divider, right = st.columns([ratio, 1, 100 - ratio], gap=None)
    toggle = """
        <button type="button" class="workspace-pane-toggle" data-pane-toggle="expand" aria-expanded="false"
                aria-label="인사이트 펼치기" title="인사이트 펼치기"><span aria-hidden="true">‹</span> 인사이트</button>
    """ if collapsible else ""
    styles = SPLIT_STYLES if collapsible else ""
    divider.html(styles + f"""
        <div role="separator" tabindex="0" class="workspace-split-grip"
             data-split="{name}" data-ratio="{ratio}" data-storage-key="{storage_key}"
             aria-label="{label}" aria-orientation="vertical" aria-valuemin="25"
             aria-valuemax="78" aria-valuenow="{ratio}"></div>
        {toggle}
    """ + SPLIT_SCRIPT, unsafe_allow_javascript=True)
    return left, right


SPLIT_STYLES = """
                <style>
                    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip) {
                        --pane-left: 45fr;
                        --pane-right: 55fr;
                        display: grid;
                        grid-template-columns: minmax(0, var(--pane-left)) 20px minmax(0, var(--pane-right));
                        align-items: start;
                        gap: 0;
                    }
                    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="work"]) {
                        --pane-left: 70fr;
                        --pane-right: 30fr;
                    }
                    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip)
                        > [data-testid="stColumn"] {
                        width: auto; min-width: 0; flex: none;
                    }
                    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip)
                        > [data-testid="stColumn"]:nth-child(2) {
                        position: relative; align-self: stretch;
                    }
                    .st-key-analysis-workspace [data-testid="stElementContainer"]:has(.workspace-split-grip) {
                        position: static;
                    }
                    .workspace-split-grip {
                        position: absolute; inset: 0; min-height: 40px; cursor: col-resize; touch-action: none;
                    }
                    .workspace-split-grip::before, .workspace-split-grip::after {
                        content: ""; position: absolute; left: 50%; transform: translateX(-50%);
                        background: #b9b3af;
                    }
                    .workspace-split-grip::before { width: 1px; inset-block: 0; opacity: .55; }
                    .workspace-split-grip::after {
                        width: 4px; height: 30px; top: 50%; transform: translate(-50%, -50%); border-radius: 4px;
                    }
                    .workspace-split-grip:hover::after, .workspace-split-grip:focus-visible::after,
                    [data-workspace-resizing] .workspace-split-grip::after { background: #bf3043; }
                    .workspace-split-grip:focus-visible { outline: 2px solid #bf3043; outline-offset: -4px; }
                    [data-workspace-resizing] { cursor: col-resize; user-select: none; }
                    .st-key-summary-chart-layout { container-type: inline-size; }
                    .workspace-pane-toggle {
                        width: 20px; display: grid; place-items: center; padding: 0;
                        border: 1px solid var(--st-border-color, #b9b3af); border-radius: .35rem;
                        background: var(--st-background-color, white); color: var(--st-text-color, #333);
                        font: inherit; line-height: 1; cursor: pointer;
                    }
                    .workspace-pane-toggle[data-pane-toggle="expand"] {
                        position: absolute; top: var(--page-tab-height); inset-inline-end: 0; z-index: 2;
                        display: none; width: max-content; white-space: nowrap;
                    }
                    [data-pane-collapsed] .workspace-pane-toggle[data-pane-toggle="expand"] {
                        display: inline-flex; align-items: center; gap: 6px;
                    }
                    [data-pane-collapsed]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip) {
                        grid-template-columns: minmax(0, 1fr) 20px;
                    }
                    [data-pane-collapsed] > [data-testid="stColumn"]:nth-child(3) { display: none; }
                    [data-pane-collapsed] > [data-testid="stColumn"]:nth-child(2) .workspace-split-grip { visibility: hidden; }
                    @media (min-width: 901px) {
                        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="work"])
                            > [data-testid="stColumn"]:not(:nth-child(2)) {
                            max-height: min(72vh, 760px); overflow-y: auto;
                        }
                    }
                    @media (max-width: 900px) {
                        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="work"]) {
                            grid-template-columns: minmax(0, 1fr);
                            gap: 16px;
                        }
                        .workspace-split-grip[data-split="work"] { display: none; }
                        [data-testid="stHorizontalBlock"]:not([data-pane-collapsed]):has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="work"])
                            > [data-testid="stColumn"]:nth-child(2) { display: none; }
                        .workspace-pane-toggle[data-pane-toggle="expand"] {
                            position: static; margin-inline-start: auto;
                        }
                    }
                    @container (max-width: 579px) {
                        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="summary-chart"]) {
                            grid-template-columns: minmax(0, 1fr);
                            gap: 16px;
                        }
                        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(2) .workspace-split-grip[data-split="summary-chart"])
                            > [data-testid="stColumn"]:nth-child(2) { display: none; }
                    }
                </style>
"""


SPLIT_SCRIPT = """
                <script>
                    if (!customElements.get('workspace-split-controller')) {
                        customElements.define('workspace-split-controller', class extends HTMLElement {
                            connectedCallback() {
                                const grip = this.parentElement;
                                const row = grip.closest('[data-testid="stHorizontalBlock"]');
                                if (!row) return;
                                const storageKey = grip.dataset.storageKey;
                                const startRatio = Number(grip.dataset.ratio);
                                const outer = grip.dataset.split === 'work';
                                const controller = new AbortController();
                                const options = {signal: controller.signal};
                                let preferred = startRatio;
                                let ratio = startRatio;
                                let drag;
                                try {
                                    const saved = Number(sessionStorage.getItem(storageKey));
                                    if (saved >= 25 && saved <= 78) preferred = saved;
                                } catch {}
                                function bounds() {
                                    const width = grip.offsetWidth;
                                    const available = row.getBoundingClientRect().width - width;
                                    if (!width || available <= 0) return null;
                                    const min = Math.min(60, Math.max(25, Math.ceil((outer ? 325 : 245) / available * 100)));
                                    const max = Math.max(min, Math.min(78, Math.floor((available - (outer ? 290 : 260)) / available * 100)));
                                    return {available, min, max};
                                }
                                function setRatio(next, persist = false) {
                                    const limits = bounds();
                                    if (!limits) return;
                                    ratio = Math.min(limits.max, Math.max(limits.min, Math.round(next)));
                                    row.style.setProperty('--pane-left', ratio + 'fr');
                                    row.style.setProperty('--pane-right', (100 - ratio) + 'fr');
                                    grip.setAttribute('aria-valuemin', limits.min);
                                    grip.setAttribute('aria-valuemax', limits.max);
                                    grip.setAttribute('aria-valuenow', ratio);
                                    grip.setAttribute('aria-valuetext', '왼쪽 ' + ratio + '%, 오른쪽 ' + (100 - ratio) + '%');
                                    if (persist) {
                                        preferred = ratio;
                                        try { sessionStorage.setItem(storageKey, ratio); } catch {}
                                    }
                                }
                                function setCollapsed(collapsed) {
                                    row.toggleAttribute('data-pane-collapsed', collapsed);
                                    try { sessionStorage.setItem(storageKey + '.collapsed', String(collapsed)); } catch {}
                                    if (!collapsed) setRatio(preferred);
                                }
                                if (outer) {
                                    try {
                                        row.toggleAttribute('data-pane-collapsed', sessionStorage.getItem(storageKey + '.collapsed') !== 'false');
                                    } catch { row.setAttribute('data-pane-collapsed', ''); }
                                    row.addEventListener('click', event => {
                                        const button = event.target.closest?.('button[data-pane-toggle]');
                                        if (!button) return;
                                        const collapsed = button.dataset.paneToggle === 'collapse';
                                        setCollapsed(collapsed);
                                        row.querySelector(collapsed ? '[data-pane-toggle="expand"]' : '[data-pane-toggle="collapse"]')?.focus();
                                    }, options);
                                }
                                grip.addEventListener('pointerdown', event => {
                                    if (event.button !== 0 || drag) return;
                                    drag = {id: event.pointerId, offset: event.clientX - grip.getBoundingClientRect().left};
                                    grip.setPointerCapture(event.pointerId);
                                    row.dataset.workspaceResizing = '';
                                    grip.focus();
                                    event.preventDefault();
                                }, options);
                                grip.addEventListener('pointermove', event => {
                                    if (drag?.id !== event.pointerId) return;
                                    const limits = bounds();
                                    if (limits) setRatio((event.clientX - row.getBoundingClientRect().left - drag.offset) * 100 / limits.available, true);
                                }, options);
                                for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) {
                                    grip.addEventListener(name, event => {
                                        if (drag?.id !== event.pointerId) return;
                                        drag = null;
                                        delete row.dataset.workspaceResizing;
                                    }, options);
                                }
                                grip.addEventListener('dblclick', () => setRatio(startRatio, true), options);
                                grip.addEventListener('keydown', event => {
                                    const limits = bounds();
                                    if (!limits) return;
                                    const values = {ArrowLeft: ratio - 2, ArrowRight: ratio + 2, Home: limits.min, End: limits.max};
                                    if (!Object.hasOwn(values, event.key)) return;
                                    event.preventDefault();
                                    setRatio(values[event.key], true);
                                }, options);
                                const resize = new ResizeObserver(() => setRatio(preferred));
                                resize.observe(row);
                                this.cleanup = () => {
                                    resize.disconnect();
                                    controller.abort();
                                    delete row.dataset.workspaceResizing;
                                };
                                setRatio(preferred);
                            }
                            disconnectedCallback() {
                                this.cleanup?.();
                            }
                        });
                    }
                    document.querySelectorAll('.workspace-split-grip:empty')
                        .forEach(grip => grip.append(document.createElement('workspace-split-controller')));
                </script>
"""

