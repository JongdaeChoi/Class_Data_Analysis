SUMMARY_DRAG = """
<style>
.st-key-summary-available-columns [draggable="true"] {
    pointer-events: auto;
    cursor: grab;
    user-select: none;
    -webkit-user-drag: element;
}
.st-key-summary-available-columns [draggable="true"] > * {
    pointer-events: none;
}
.st-key-summary-available-columns [data-drag-active] {
    outline: 2px solid #bf3043;
    outline-offset: -2px;
    opacity: .65;
    cursor: grabbing;
}
.st-key-summary-group-columns[data-drag-over] [role="group"]:has(> [data-testid="stMultiSelectTagsContainer"]) {
    outline: 2px solid #bf3043;
    outline-offset: -2px;
}
</style>
<script>
(() => {
    const sourceSelector = '.st-key-summary-available-columns';
    const targetSelector = '.st-key-summary-group-columns';
    const tagSelector = '[data-testid="stMultiSelectTagsContainer"] [role="group"] > span';
    const root = document.querySelector('.st-key-summary-chart-layout');
    if (!root) return;
    root.summaryDragCleanup?.();
    const controller = new AbortController();
    const options = {signal: controller.signal};
    let column = null;
    let pending = null;
    let timeout = null;

    function stopPending() {
        pending?.disconnect();
        pending = null;
        clearTimeout(timeout);
    }
    function clearDrag() {
        column = null;
        root.querySelectorAll('[data-drag-active], [data-drag-over]').forEach(node => {
            node.removeAttribute('data-drag-active');
            node.removeAttribute('data-drag-over');
        });
    }
    function markTags() {
        root.querySelectorAll(sourceSelector + ' ' + tagSelector).forEach(tag => {
            tag.draggable = true;
            tag.title = '열 선택 영역으로 드래그';
        });
    }
    function hideLimitMessage() {
        if (!root.isConnected) {
            root.summaryDragCleanup?.();
            return;
        }
        const input = root.querySelector(targetSelector + ' [role="combobox"]');
        const menu = document.getElementById(input?.getAttribute('aria-controls'));
        if (menu?.textContent.includes('You can only select up to')) {
            menu.style.display = 'none';
            root.querySelector(sourceSelector + ' ' + tagSelector)?.focus();
        }
    }
    const tagsObserver = new MutationObserver(markTags);
    tagsObserver.observe(root, {childList: true, subtree: true});
    const menuObserver = new MutationObserver(hideLimitMessage);
    menuObserver.observe(document.body, {childList: true, subtree: true});
    markTags();

    root.addEventListener('dragstart', event => {
        const tag = event.target.closest?.(sourceSelector + ' ' + tagSelector);
        if (!tag) return;
        column = tag.getAttribute('aria-label');
        tag.setAttribute('data-drag-active', '');
        event.dataTransfer.setData('text/plain', column);
        event.dataTransfer.effectAllowed = 'copy';
    }, options);
    root.addEventListener('dragover', event => {
        const target = event.target.closest?.(targetSelector);
        if (!target || column === null) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
        target.setAttribute('data-drag-over', '');
    }, options);
    root.addEventListener('dragleave', event => {
        const target = event.target.closest?.(targetSelector);
        if (target && !target.contains(event.relatedTarget)) target.removeAttribute('data-drag-over');
    }, options);
    root.addEventListener('dragend', () => {
        clearDrag();
    }, options);
    root.addEventListener('drop', event => {
        const target = event.target.closest?.(targetSelector);
        if (!target || column === null) return;
        event.preventDefault();
        target.removeAttribute('data-drag-over');
        const name = column;
        clearDrag();
        const selected = Array.from(target.querySelectorAll(tagSelector), tag =>
            tag.getAttribute('aria-label'));
        if (selected.includes(name) || selected.length >= 3) return;
        const input = target.querySelector('[role="combobox"]');
        if (!input || input.disabled) return;
        stopPending();
        function chooseOption() {
            const menu = document.getElementById(input.getAttribute('aria-controls'));
            const option = Array.from(menu?.querySelectorAll('[role="option"]') || []).find(node =>
                node.textContent === name && node.getAttribute('aria-disabled') !== 'true');
            if (!option) return;
            stopPending();
            option.click();
            root.querySelector(sourceSelector + ' ' + tagSelector)?.focus();
        }
        pending = new MutationObserver(chooseOption);
        pending.observe(document.body, {childList: true, subtree: true});
        timeout = setTimeout(stopPending, 2000);
        const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        setValue.call(input, name);
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.click();
        chooseOption();
    }, options);
    root.summaryDragCleanup = () => {
        clearDrag();
        controller.abort();
        tagsObserver.disconnect();
        menuObserver.disconnect();
        stopPending();
    };
})();
</script>
"""
