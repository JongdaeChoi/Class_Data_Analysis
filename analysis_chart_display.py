"""Streamlit components for chart display, export and analysis history."""
from html import unescape
import re

import streamlit as st

from chart_editor import EDITOR_MOCKUP, _replace


@st.cache_resource(max_entries=1)
def _editor_component(mockup_mtime_ns):
    # Reuse the approved editor while keeping the full prototype self-contained.
    page = unescape(EDITOR_MOCKUP.read_text(encoding="utf-8"))
    editor = page.split('<div id="scan-chart-editor">', 1)[1]
    editor, script = editor.split("<script>", 1)
    script = script.split("</script>", 1)[0].strip()
    css, markup = editor.split("</style>", 1)
    css = css.split("<style>", 1)[1]
    palette = re.search(r'<details class="review-style-color">.*?</details>', page, re.S)[0]
    palette_css = page.split(".review-style-color {position:relative;}", 1)[1].split(".review-style-multi summary", 1)[0]
    css += ".review-style-color {position:relative;}" + palette_css
    css += '''
    #data-preview-mock {--style-control-height:28px;font:12px/1.4 Arial,"Malgun Gothic",sans-serif;}
    #scan-chart-editor :is(button,input,select,summary):focus-visible {outline:2px solid #0059e6;outline-offset:1px;}
    #scan-chart-editor nav button[aria-pressed="true"] {background:#dceaff;border-color:#80adf6;}
    #scan-chart-editor button:not(:disabled) {cursor:pointer;}
    '''
    script = _replace(script, "(()=>{\n'use strict';",
                      "export default function({parentElement,data,setStateValue,setTriggerValue}) {")
    script = _replace(script, "const root=document.getElementById('scan-chart-editor'), el=s=>root.querySelector(s);",
                      """const root=parentElement.querySelector('#scan-chart-editor');
root.setView=setStateValue;
root.reportPreset=setTriggerValue;
if (root.receiveChart) {
 if (root.chartRevision!==data.revision) {
  root.chartRevision=data.revision;
  root.appliedChange=undefined;
  root.receiveChart(data.model,data.presetKey);
 }
 root.applyChartChange(data.change);
 root.saveRequestedChart(data.saveRequest);
 root.handlePresetRequest(data.presetRequest);
 return;
}
const el=s=>root.querySelector(s);""")
    script = _replace(script, "document.querySelector('#review-style-dialog .review-style-color')",
                      "parentElement.querySelector('template').content.querySelector('.review-style-color')")
    script = _replace(script, "window.addEventListener('mock-summary-chart', ({detail})=>{",
                      "function receiveChart(detail){\n root.defaultChartTitle=detail.defaultTitle;")
    script = _replace(script, "t===startType && startTitle ? startTitle : types[t]",
                      "t===startType ? (root.defaultChartTitle || startTitle || types[t]) : types[t]")
    script = _replace(script, "parent.postMessage({kind:'review-chart-png',image,name:types[state.type]+'-차트.png'},'*');",
                      """const link=element('a'), downloadURL=URL.createObjectURL(image);
  link.href=downloadURL;link.download=(startTitle||types[state.type])+'-차트.png';
  root.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(downloadURL),1000);""")
    script = _replace(script, """picker.value=state.type;tabs();inspector();render();
}""", """picker.value=state.type;tabs();inspector();render();
if(root.chartRevision!==undefined) publishView();
}""")
    script = _replace(script, "input.onchange=null;", "input.onchange=publishView;")
    script = _replace(script, """const saveButton=document.getElementById('save-summary-chart');
saveButton.onclick=async()=>{
 saveButton.disabled=true;
 try{await save()}finally{saveButton.disabled=false}
};""", """root.saveRequestedChart=request=>{
 if(request==null || request===root.lastSaveRequest)return;
 root.lastSaveRequest=request;
 void save();
};""")
    script = _replace(script, """ choose('common');
});
let previousWidth=0;new ResizeObserver(()=>{if(stage.clientWidth!==previousWidth){previousWidth=stage.clientWidth;render()}}).observe(stage);
update()
})();""", """ choose('common');
}
root.receiveChart=(model,presetKey)=>{
 let previous;
 if(model.refreshStyle&&root.presetEditor&&state.type===model.startType){
  const current=chart(), defaults=chartDefaults(state.type);
  const labels=Object.fromEntries(['title','xTitle','yTitle']
   .filter(key=>current[key]!==defaults[key]).map(key=>[key,current[key]]));
  previous={preset:root.presetEditor.read(),labels};
 }
 receiveChart({...model,allowAxisSwap:true,bindStyle:editor=>{
  root.presetEditor=editor;
  // Keep the workstation's display preferences separate from workbook data.
  root.presetStorageKey='class-excel-chart-style-v1:'+presetKey;
  const style=model.analysisStyle || previous;
  if(style){
   editor.apply(style.preset,false);
   const c=chart();
   for(const key of ['title','xTitle','yTitle']){
    if(typeof style.labels?.[key]==='string') c[key]=style.labels[key];
   }
   const details=style.details;
   if(details){
    if(state.type==='hist'){
     if(Number.isFinite(details.binStart)) c.binStart=Math.max(valueMin,Math.min(valueMax,details.binStart));
     if(Number.isFinite(details.binWidth)) c.binWidth=details.binWidth;
     c.bins=Math.max(1,Math.min(16,Math.round(c.bins)));
     c.binWidth=Math.max(Number.MIN_VALUE,(valueMax-valueMin)/100,c.binWidth);
    }
    if(Number.isFinite(details.heatMin)&&Number.isFinite(details.heatMax)&&details.heatMin<details.heatMax){
     c.heatMin=details.heatMin;
     c.heatMax=details.heatMax;
    }
    indices().forEach(s=>{
     const name=details.names?.[seriesColorKey(s)];
     if(typeof name==='string') c.names[s]=name;
    });
    for(const {series, category, appearance} of Array.isArray(details.items)?details.items:[]){
     if(typeof series!=='string'||typeof category!=='string'||!appearance)continue;
     const s=indices().find(index=>seriesColorKey(index)===series);
     const i=hours.findIndex((label,index)=>(categoryKeys[index]||label)===category);
     if(s===undefined||i<0)continue;
     c.items[s+'_'+i]=Object.fromEntries(Object.entries(appearance)
      .filter(([key,value])=>['color','opacity','width','border','stroke','strokeWidth','shape','fill'].includes(key)
       && ['string','number','boolean'].includes(typeof value)));
    }
   }
   return;
  }
  try{
   const preset=JSON.parse(localStorage.getItem(root.presetStorageKey));
   if(preset)editor.apply(preset,false);
  }catch{
   root.reportPreset('preset_result','read_error');
  }
 }});
};
root.handlePresetRequest=request=>{
 if(!request||request.id===root.lastPresetRequest)return;
 root.lastPresetRequest=request.id;
 try{
  if(request.action==='save'){
   localStorage.setItem(root.presetStorageKey,JSON.stringify(root.presetEditor.read()));
   root.reportPreset('preset_result','saved');
  }else if(request.action==='reset'){
   localStorage.removeItem(root.presetStorageKey);
   root.presetEditor.apply(null);
  }
 }catch{
  root.reportPreset('preset_result',request.action==='reset'?'reset_error':'write_error');
 }
};
function publishView(){
 const c=chart(), g=state.common;
 const horizontal=horizontalBars();
 const t=state.type, heat=t==='heat'?heatPalette(c):null;
 const byCategory=['pie','tree','sunburst','hist'].includes(t)||(t==='bar'&&!barUsesSeries());
 const colors=heat ? [heat.low,heat.mid,heat.high].filter(Boolean) :
  t==='line' ? indices().slice(0,8).map(s=>lineStroke(c,s)) :
  t==='bubble'&&coefficientMatrix() ? [signedBubbleColor(c,-1),signedBubbleColor(c,1)] :
  byCategory ? (t==='hist'?histogram():hours).slice(0,8).map((item,i)=>style(0,i,t==='hist'?item.label:undefined).color) :
  indices().slice(0,8).map(s=>style(s,0).color);
 const shorten=value=>String(value).slice(0,160);
 const displayedType=state.type==='bar'
  ? ({'누적':'누적막대','100% 누적':'100% 누적막대'}[c.layout] || (startTitle==='막대'?'막대':'그룹막대'))
  : types[state.type];
 const defaults=chartDefaults(t);
 const details={};
 if(t==='hist'&&c.binStart!==defaults.binStart) details.binStart=c.binStart;
 if(t==='hist'&&c.binMode==='폭') details.binWidth=c.binWidth;
 if(t==='heat'&&(c.heatMin!==defaults.heatMin||c.heatMax!==defaults.heatMax)){
  details.heatMin=c.heatMin;
  details.heatMax=c.heatMax;
 }
 details.names=Object.fromEntries(indices().filter(s=>c.names[s]!==seriesNames[s])
  .map(s=>[seriesColorKey(s),c.names[s]]));
 details.items=rawScatter||t==='hist'?[]:Object.entries(c.items).flatMap(([id,appearance])=>{
  const [s,i]=id.split('_').map(Number);
  const category=categoryKeys[i]||hours[i];
  return typeof category==='string'&&Object.keys(appearance).length
   ? [{series:seriesColorKey(s),category,appearance}]:[];
 });
 const view={revision:root.chartRevision, title:shorten(c.title), titleOn:c.titleOn,
  x:shorten(horizontal?c.yTitle:c.xTitle), y:shorten(horizontal?c.xTitle:c.yTitle), colors,
  ...(state.type==='bar'?{orientation:horizontal?'가로':'세로'}:{}),
  displayedType, facet:facetOK() && c.facet!=='없음' ? (seriesTitle || '계열') : '없음',
  markColors:Object.entries(c.items).filter(([,item])=>item.color).slice(0,8)
   .map(([id,item])=>[id,item.color]),
  legend:c.legend, legendNames:c.names.slice(0,8).map(shorten),
  grid:c.grid, layout:c.layout, showValues:c.show, background:g.bg, titleSize:c.titleSize,
  width:g.width, height:g.height, dpi:g.dpi,
  analysisStyle:{preset:root.presetEditor.read(),labels:{title:c.title,xTitle:c.xTitle,yTitle:c.yTitle},details}};
 const signature=JSON.stringify(view);
 if(signature!==root.viewSignature){
  root.viewSignature=signature;
  root.setView('view',view);
 }
}
root.applyChartChange=change=>{
 if(!change || root.appliedChange===change.id)return;
 root.appliedChange=change.id;
 const c=chart();
 if(change.title!=null){c.title=change.title;c.titleOn=true;}
 if(change.color!=null){
  setSingleChartColor(c,state.type,change.color);
  if(state.type==='bar'){
   for(const item of c.series)delete item.color;
   for(const item of Object.values(c.items))delete item.color;
  }
 }
 update();
};
root.chartRevision=data.revision;
root.receiveChart(data.model,data.presetKey);
root.applyChartChange(data.change);
root.saveRequestedChart(data.saveRequest);
root.handlePresetRequest(data.presetRequest);
let previousWidth=stage.clientWidth;
const observer=new ResizeObserver(()=>{
 if(!root.isConnected){observer.disconnect();return;}
 if(stage.clientWidth!==previousWidth){previousWidth=stage.clientWidth;render();}
});
observer.observe(stage);
}
""")
    html = f'<div id="data-preview-mock"><div id="scan-chart-editor">{markup}</div><template>{palette}</template></div>'
    return st.components.v2.component("analysis_chart_editor_history", html=html, css=css, js=script)


def show_editor(model, revision, key, change=None, *, preset_key, save_request=None, preset_request=None):
    """Render the editor and forward chart toolbar actions."""
    editor = _editor_component(EDITOR_MOCKUP.stat().st_mtime_ns)
    result = editor(
        data={"model": model, "revision": revision, "change": change, "saveRequest": save_request,
              "presetKey": preset_key, "presetRequest": preset_request},
        key=key, on_view_change=lambda: None, on_preset_result_change=lambda: None,
    )
    if message := {
        "saved": "스타일 저장됨",
        "read_error": "저장된 스타일을 불러올 수 없습니다.",
        "write_error": "스타일을 저장할 수 없습니다.",
        "reset_error": "기본값으로 복원할 수 없습니다.",
    }.get(result.get("preset_result")):
        st.toast(message)
    view = result.get("view")
    if not isinstance(view, dict) or view.get("revision") != revision:
        return None
    evidence = {
        label: view[field] for label, field in {
            "제목": "title", "제목 표시": "titleOn", "X축 표시 이름": "x", "Y축 표시 이름": "y",
            "표시 유형": "displayedType", "표시 방향": "orientation", "분할 변수": "facet",
            "색상": "colors", "개별 표식 색상": "markColors", "범례 표시": "legend", "범례 이름": "legendNames",
            "눈금선 표시": "grid", "배열": "layout", "값 표시": "showValues", "배경색": "background",
            "제목 크기": "titleSize", "가로 (cm)": "width", "세로 (cm)": "height", "DPI": "dpi",
        }.items() if field in view
    }
    return evidence, view.get("analysisStyle")


def show_wordcloud(*args, **kwargs):
    from word_cloud_display import show_wordcloud as display
    return display(*args, **kwargs)
