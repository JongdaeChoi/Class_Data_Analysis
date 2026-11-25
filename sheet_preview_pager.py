import streamlit as st


@st.cache_resource
def _preview_pager():
    return st.components.v2.component(
        "analysis_sheet_preview_pager",
        html='<nav aria-label="미리보기 페이지"></nav>',
        css="""
            nav {display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:6px;}
            button {
                box-sizing:border-box;height:28px;min-width:28px;padding:0 6px;
                font:12px Arial,"Malgun Gothic",sans-serif;
                border:1px solid #dedad7;border-radius:0;background:#fff;color:#26364c;cursor:pointer;
            }
            button[aria-current="page"] {background:#0059e6;border-color:#0059e6;color:#fff;font-weight:600;}
            button:disabled {color:#929292;background:#f7f6f5;cursor:default;}
            button:focus-visible {outline:2px solid #0059e6;outline-offset:1px;}
        """,
        js="""
            export default function({data, parentElement, setTriggerValue}) {
                const nav = parentElement.querySelector('nav');
                const {page, count} = data;
                const previous = nav.dataset.page;
                if (Number(previous) === page && Number(nav.dataset.count) === count) return;
                nav.dataset.page = page;
                nav.dataset.count = count;
                if (previous && Number(previous) !== page) {
                    requestAnimationFrame(() => {
                        const scroll = nav.ownerDocument.querySelector('.st-key-sheet-preview-grid .dvn-scroller');
                        if (scroll) scroll.scrollTop = 0;
                    });
                }
                const focused = nav.contains(nav.getRootNode().activeElement);
                nav.replaceChildren();

                function addButton(text, label, target, disabled = false, current = false) {
                    const button = document.createElement('button');
                    button.type = 'button';
                    button.textContent = text;
                    button.setAttribute('aria-label', label);
                    button.disabled = disabled;
                    if (current) button.setAttribute('aria-current', 'page');
                    button.onclick = () => {
                        if (target !== page) setTriggerValue('page', target);
                    };
                    nav.append(button);
                }

                addButton('«', '첫 페이지', 1, page === 1);
                addButton('‹', '이전 페이지', page - 1, page === 1);
                const start = Math.max(1, Math.min(page - 2, count - 4));
                for (let index = start; index <= Math.min(count, start + 4); index++) {
                    addButton(String(index), index + ' 페이지', index, false, index === page);
                }
                addButton('›', '다음 페이지', page + 1, page === count);
                addButton('»', '마지막 페이지', count, page === count);
                if (focused) nav.querySelector('[aria-current="page"]').focus({preventScroll:true});
            }
        """,
    )


def show_preview_pager(page, count, on_select):
    key = "sheet_preview_pager"

    def select_page():
        target = st.session_state.get(key, {}).get("page")
        if type(target) is int and 1 <= target <= count:
            on_select(target)

    _preview_pager()(data={"page": page, "count": count}, key=key, on_page_change=select_page)
