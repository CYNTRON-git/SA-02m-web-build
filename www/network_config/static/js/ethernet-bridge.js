/* Direct 2ETH mode selection. Server-side port interlocks remain mandatory. */
(() => {
  'use strict';
  const pane=document.getElementById('tab-network');
  const box=document.getElementById('eth-bridge');
  const grid=pane?.querySelector('.network-eth-grid');
  if(!box||!grid)return;
  const el=key=>document.getElementById('eb-'+key);
  const names={separate:'Отдельно',applying:'Переключение',
    bridge:'Прозрачный',restoring:'Переключение',error:'Ошибка переключения'};
  const errors={unsupported:'Мост недоступен',busy:'Порты заняты',
    invalid:'Ошибка параметров',denied:'Действие запрещено.',
    link:'Порт недоступен',conflict:'Конфликт настроек',identity:'Изменился MAC-адрес',
    dhcp:'Нужны статические IPv4',route:'Конфликт маршрутов',ipv6:'Конфликт IPv6',
    gateway:'Активен профиль шлюза',rollback:'Ошибка переключения',
    unavailable:'Статус недоступен'};
  const own=(map,key)=>Object.prototype.hasOwnProperty.call(map,key);
  const dual=()=>!grid.classList.contains('network-eth-grid-single');
  const visible=()=>dual()&&pane.classList.contains('active')&&!document.hidden;
  let state=null,busy=false,poll=null,request=null,generation=0,running=false;
  let route='separate',failure='';
  window.sa02mEthernetBridge=()=>route;
  function interlock(next){
    const changed=next!==route;route=next;
    grid.toggleAttribute('data-bridge-locked',route!=='separate');
    if(changed)window.dispatchEvent(new Event('sa02m-ethernet-mode'));
  }
  // Capture before the legacy forms' listeners. Keep the operator's wired draft in place.
  pane.addEventListener('submit',event=>{
    if(!['net-form','net-form-eth1'].includes(event.target.id))return;
    // A first status read can already represent an active bridge after reload.
    if(dual()&&(route!=='separate'||busy||(!state&&request)||(!running&&visible()))){
      event.preventDefault();event.stopImmediatePropagation();el('refresh').focus();
    }
  },true);
  function render(){
    box.hidden=!dual()||!state?.supported;
    if(box.hidden)return;
    const key=state.state;
    el('state').textContent=key==='bridge' && state.ip ? state.ip :
      key==='separate' ? '' : uiT(names[key]);
    el('state').setAttribute('aria-label',[uiT(names[key]),state.ip].filter(Boolean).join(' · '));
    el('apply').disabled=busy||!state.allowed||key!=='separate';
    el('separate').disabled=busy||!state.allowed||!['bridge','error'].includes(key);
    el('apply').setAttribute('aria-pressed',String(key==='bridge'));
    el('separate').setAttribute('aria-pressed',String(key==='separate'));
    el('refresh').disabled=busy;
    const err=failure||state.error||(!state.allowed?'gateway':'');
    el('error').hidden=!err;
    el('error').textContent=err?uiT(own(errors,err)?errors[err]:errors.unavailable):'';
  }
  function schedule(){
    clearTimeout(poll);
    if(visible()&&running)poll=setTimeout(refresh,
      ['applying','restoring'].includes(state?.state)?650:state?.state==='error'?2500:12000);
  }
  async function call(body,controller){
    const alarm=setTimeout(()=>controller.abort(),8000);
    try{
      const params={method:body?'POST':'GET',signal:controller.signal,credentials:'same-origin',
        mode:'same-origin',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'};
      if(body){
        params.body=JSON.stringify(body);
        params.headers=withCsrfHeaders({'Content-Type':'application/json'});
      }
      const response=await fetch('cgi-bin/ethernet_bridge.cgi',params);
      const result=await response.json();
      if(!response.ok||result?.ok!==true)throw new Error(own(errors,result?.error)?result.error:'unavailable');
      return result;
    } finally {clearTimeout(alarm);}
  }
  async function refresh(after=''){
    if(!visible()||busy||request)return;
    clearTimeout(poll);
    const token=generation,ctrl=new AbortController();request=ctrl;
    try{
      const data=await call(null,ctrl);
      if(token!==generation||!visible())return;
      if(data.supported!==true){
        if(route!=='separate')throw new Error('unavailable');
        state=null;box.hidden=true;interlock('separate');return;
      }
      if(!own(names,data.state)||typeof data.allowed!=='boolean')throw new Error('unavailable');
      state=data;failure=after;
      interlock(data.state==='bridge'?'bridge':data.state==='separate'?'separate':'blocked');
      render();
    }catch{
      if(token!==generation||!visible())return;
      if(dual()){
        state={supported:true,state:'error',allowed:false};failure='unavailable';interlock('blocked');render();
      }
    }finally{
      if(request===ctrl)request=null;
      if(token===generation)schedule();
    }
  }
  async function action(key){
    if(!state?.supported||!state.allowed||!visible()||busy||el(key).disabled)return;
    const body={action:key};
    clearTimeout(poll);request?.abort();const token=++generation,ctrl=new AbortController();request=ctrl;
    busy=true;interlock('blocked');render();
    el('state').textContent=uiT('Переключение');
    let problem='';
    try{await call(body,ctrl);}
    catch(e){problem=own(errors,e.message)?e.message:'unavailable';}
    finally{
      if(request===ctrl)request=null;
      if(token===generation){busy=false;await refresh(problem);}
    }
  }
  function lifecycle(){
    const active=visible();
    if(!dual()){box.hidden=true;state=null;interlock('separate');}
    if(active===running)return;
    running=active;generation++;clearTimeout(poll);
    request?.abort();request=null;busy=false;
    if(active){
      box.hidden=true;
      if(state?.supported)interlock('blocked');
      refresh();
    }
  }
  for(const key of ['apply','separate'])el(key).onclick=()=>action(key);
  el('refresh').onclick=()=>refresh();
  const observer=new MutationObserver(lifecycle);
  observer.observe(grid,{attributes:true,attributeFilter:['class']});
  observer.observe(pane,{attributes:true,attributeFilter:['class']});
  document.addEventListener('visibilitychange',lifecycle);
  window.refreshBridgeI18n=render;
  lifecycle();
})();
