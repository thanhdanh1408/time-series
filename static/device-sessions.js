(() => {
  const root=document.getElementById('boots');
  let previous='';
  async function refresh(){
    try{
      const response=await fetch('/hardware/api/hardware/sessions',{cache:'no-store'});
      if(!response.ok)throw Error(response.status);
      const sessions=await response.json(), key=JSON.stringify(sessions);
      if(previous===key)return;
      previous=key;
      const focused=root.contains(document.activeElement)?document.activeElement.href:null;
      root.replaceChildren();
      if(!sessions.length)root.textContent='Chưa có số đo.';
      for(const {device_id,boot_id,samples,first_received} of sessions){
        const link=document.createElement('a');
        link.href='/hardware/model/capture?'+new URLSearchParams({device_id,boot_id});
        const start=new Date(first_received);
        const title=document.createElement('strong'), info=document.createElement('span');
        const count=document.createElement('span'),more=document.createElement('span');
        title.textContent=start.toLocaleDateString('vi-VN')+' · '+start.toLocaleTimeString('vi-VN');
        info.textContent=device_id+' · '+boot_id.slice(0,8);
        count.textContent=samples.toLocaleString('vi-VN')+' mẫu';
        more.textContent='Xem chi tiết →';
        link.append(title,info,count,more);
        root.append(link);
        if(focused===link.href)link.focus({preventScroll:true});
      }
    }catch(e){previous='';root.textContent='Không tải được nhật ký. '+e.message}
  }
  refresh();
  setInterval(refresh,10000);
})();