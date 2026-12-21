'use strict';
const statusEl = document.getElementById('status');
const tree = document.getElementById('tree');
function requestData(){ statusEl.textContent='正在读取方案数据…'; window.parent.postMessage({type:'loadModels'},'*'); }
document.getElementById('refresh').addEventListener('click',requestData);
function renderNode(model){
 const li=document.createElement('li');
 const name=model.productName || '未命名模型';
 if (Array.isArray(model.children) && model.children.length){
  const details=document.createElement('details'); const summary=document.createElement('summary'); summary.textContent=name; details.appendChild(summary);
  const ul=document.createElement('ul'); for (const child of model.children) ul.appendChild(renderNode(child)); details.appendChild(ul); li.appendChild(details);
  if(model.elementId){const btn=document.createElement('button');btn.textContent='选中该组合';btn.addEventListener('click',()=>selectModel(model.elementId));li.appendChild(btn);}
 } else { const btn=document.createElement('button');btn.className='node';btn.textContent=name;btn.disabled=!model.elementId;btn.addEventListener('click',()=>selectModel(model.elementId));li.appendChild(btn); }
 return li;
}
function selectModel(elementId){window.parent.postMessage({type:'selectModel',elementId},'*');}
window.addEventListener('message',event=>{
 const msg=event.data;if(!msg || typeof msg !== 'object') return;
 if(msg.action==='models') { tree.replaceChildren(); const groups=msg.groups || []; let count=0; for(const group of groups){ if(!Array.isArray(group.items)||!group.items.length)continue;count+=group.items.length;const details=document.createElement('details');details.open=true;const summary=document.createElement('summary');summary.textContent=group.label+'（'+group.items.length+'）';details.appendChild(summary);const ul=document.createElement('ul');for(const item of group.items) ul.appendChild(renderNode(item));details.appendChild(ul);tree.appendChild(details); } statusEl.textContent=(count?'已读取 '+count+' 个顶层模型。':'当前方案未读取到定制模型。')+(msg.errors && msg.errors.length?' 部分接口失败：'+msg.errors.join('；'):''); }
 if(msg.action==='error')statusEl.textContent='读取失败：'+msg.message;
 if(msg.action==='selected')statusEl.textContent=msg.ok?'已发送选中请求，请查看设计器。':'选中失败：'+msg.message;
});
requestData();
