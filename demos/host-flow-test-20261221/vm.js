'use strict';
const frame = IDP.Miniapp.view.defaultFrame;
frame.mount(IDP.Miniapp.view.mountPoints.main);
frame.resize(500, 600);
function send(payload){frame.postMessage(payload, '*');}
async function loadModels(){
 const sources=[['定制家居',()=>IDP.DB.Methods.findWardrobeListAsync()],['定制家居副本',()=>IDP.DB.Methods.findWardrobeCopyListAsync()],['定制厨卫',()=>IDP.DB.Methods.findCabinetListAsync()],['定制厨卫副本',()=>IDP.DB.Methods.findCabinetCopyListAsync()]];
 const groups=[];const errors=[];
 for(const [label,load] of sources){try{const items=await load();groups.push({label,items:Array.isArray(items)?items:[]});}catch(error){errors.push(label+': '+String(error && error.message || error));}}
 send({action:'models',groups,errors});
}
frame.onMessageReceive(async data=>{
 if(!data || typeof data !== 'object') return;
 if(data.type==='loadModels'){try{await loadModels();}catch(error){send({action:'error',message:String(error && error.message || error)});}}
 if(data.type==='selectModel') {try {if(!data.elementId || !data.elementId.id)throw new Error('模型缺少 elementId');IDP.Interaction.setSelectedElements([data.elementId]);send({action:'selected',ok:true});}catch(error){send({action:'selected',ok:false,message:String(error && error.message || error)});}}
});
