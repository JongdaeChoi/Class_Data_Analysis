"""The existing word cloud editor with the analysis toolbar's PNG action."""
from html import unescape
import re

import streamlit as st

from chart_editor import EDITOR_MOCKUP, _replace


@st.cache_resource(max_entries=1)
def _wordcloud_component(mockup_mtime_ns):
    # Use the reviewed mockup for controls, placement and preview/export parity.
    page = unescape(EDITOR_MOCKUP.read_text(encoding="utf-8"))
    markup = re.search(r'<section id="wordcloud-editor".*?</section>', page, re.S)[0]
    palette = re.search(r'<details class="review-style-color">.*?</details>', page, re.S)[0]
    css = page[page.index("#wordcloud-editor {margin-top"):page.index("#eda-word-tabs,#summary-word-tabs")]
    css += page[page.index(".review-style-color {position:relative;}"):page.index(".review-style-multi summary")]
    css += '''
    #wordcloud-component {--style-control-height:28px;font:12px/1.4 Arial,"Malgun Gothic",sans-serif;color:#24334a;}
    #wordcloud-component [hidden] {display:none!important;}
    #wordcloud-component :is(button,select,summary):focus-visible {outline:2px solid #0059e6;outline-offset:1px;}
    #wordcloud-component button {font:inherit;height:28px;border:1px solid #c7d5e8;border-radius:0;background:white;color:inherit;cursor:pointer;}
    #wordcloud-component button:disabled {cursor:default;}
    #wordcloud-preview {display:block;width:100%;height:auto;}
    '''
    script = page[page.index("  const cloudValue = key"):page.index("  function createRawSummary()")].rstrip()
    script = _replace(script, "find('#review-style-dialog .review-style-color')",
                      "root.querySelector('template').content.querySelector('.review-style-color')")
    script = _replace(script, """  document.addEventListener('pointerdown',event => {
    const inside=event.target.closest('#wordcloud-properties .review-style-color');
    closeWordCloudPalettes(inside);
  });""", """  root.addEventListener('focusout', event => {
    const picker = event.target.closest('.review-style-color');
    if (picker && !picker.contains(event.relatedTarget)) picker.open = false;
  });
  root.addEventListener('pointerdown', event => {
    closeWordCloudPalettes(event.target.closest('.review-style-color'));
  });""")
    script = _replace(script, """      parent.postMessage({kind:'review-chart-png',image,name:'워드 클라우드.png'},'*');""",
                      """      const url = URL.createObjectURL(image);
      const link = document.createElement('a');
      link.href = url;
      link.download = '워드 클라우드.png';
      root.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);""")
    script = '''
export default function({parentElement, data, setStateValue}) {
  const root = parentElement.querySelector('#wordcloud-component');
  root.setProperties = setStateValue;
  if (root.updateWordCloud) {
    root.updateWordCloud(data);
    root.saveRequestedWordCloud(data.saveRequest);
    return;
  }
  const find = selector => root.querySelector(selector);
  const wordCloudEditor = find('#wordcloud-editor');
  const wordCloudProperties = find('#wordcloud-properties');
  const wordCloud = find('#wordcloud-preview');
  const saveWordCloud = document.createElement('button');
  const wordCloudNotice = find('#wordcloud-notice');
  const notice = (element, message) => {
    element.textContent = message;
    element.hidden = !message;
  };
  let summaryResult, wordCloudScene, wordCloudFrame = null;
''' + script + '''
  const fields = [...wordCloudProperties.querySelectorAll('input[id^="wordcloud-"], select[id^="wordcloud-"]')];
  function publishProperties() {
    const options = Object.fromEntries(fields.map(field => [field.id, field.value]));
    const properties = {revision:summaryResult.revision, options};
    const signature = JSON.stringify(properties);
    if (root.propertiesSignature !== signature) {
      root.propertiesSignature = signature;
      root.setProperties('properties',properties);
    }
  }
  wordCloudProperties.addEventListener('change', publishProperties);
  root.saveRequestedWordCloud = request => {
    if(request == null || request === root.lastSaveRequest) return;
    root.lastSaveRequest = request;
    void saveWordCloud.onclick();
  };
  root.updateWordCloud = next => {
    if (summaryResult?.revision === next.revision) return;
    summaryResult = next;
    if (next.options) {
      for(const field of fields) {
        const value = next.options[field.id];
        if (typeof value !== 'string') continue;
        if (field.tagName === 'SELECT' && ![...field.options].some(option => option.value === value)) continue;
        field.value = value;
      }
    }
    drawWordCloud();
    refreshWordCloudProperties();
    publishProperties();
  };
  root.updateWordCloud(data);
  root.saveRequestedWordCloud(data.saveRequest);
}
'''
    return st.components.v2.component(
        "analysis_wordcloud_with_toolbar", html=f'<div id="wordcloud-component">{markup}<template>{palette}</template></div>',
        css=css, js=script,
    )


def show_wordcloud(table, column, revision, key, options=None, *, save_request=None):
    editor = _wordcloud_component(EDITOR_MOCKUP.stat().st_mtime_ns)
    # The reviewed editor can display up to 100 ranked words.
    result = editor(
        data={"column": column, "records": table.head(100).values.tolist(), "revision": revision,
              "options": options, "saveRequest": save_request},
        key=key, on_properties_change=lambda: None,
    )
    properties = result.get("properties")
    return properties["options"] if isinstance(properties, dict) and properties.get("revision") == revision else None
