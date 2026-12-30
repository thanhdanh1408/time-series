'use strict';
const detectors=['isolation_forest','lstm_autoencoder'];
const alertLabels=['Trong ngưỡng','IF cảnh báo','LSTM cảnh báo','Cả hai mô hình cảnh báo'];
const precision=value=>value==null?'—':Number(value.toPrecision(5)).toString();
const alertMask=row=>(row.isolation_forest_label===1?1:0)+(row.lstm_autoencoder_label===1?2:0);
let liveVersion=0, captureKey='', captureRows=[], alerts=[], alertPage=0;
const pageSize=10;

function liveState(level,title,detail){
  $('liveAlert').dataset.level=level;
  if($('liveLabel').textContent!==title)$('liveLabel').textContent=title;
  $('liveDetail').textContent=detail;
}

async function updateLive(health){
  const version=++liveVersion;
  const latest=health?.latest;
  if(!health)return liveState('idle','Mất kết nối máy chủ','Không thể cập nhật dự đoán.');
  if(health.device_status==='sensor_error')return liveState('idle','Lỗi cảm biến','Chưa có số đo hợp lệ để đánh giá.');
  if(!health.device_connected||!latest)return liveState('idle','Chờ kết nối ESP32','Chưa có dữ liệu trực tiếp.');
  if(!apiBase)return liveState('idle','Chưa kết nối mô hình','Mở trang thiết bị trên máy chủ tích hợp.');
  const seq='Mẫu '+latest.sequence_number+' · '+new Date(latest.received_at).toLocaleTimeString('vi-VN');
  try{
    // Only attach a verdict to the exact sensor reading shown in the live cards.
    for(let attempt=0;attempt<3;attempt++){
      const healthModel=await get('/model/api/model/health');
      if(version!==liveVersion)return;
      const p=healthModel.latest;
      if(healthModel.error)return liveState('idle','Mô hình chưa sẵn sàng',seq);
      if(p&&p.device_id===latest.device_id&&p.boot_id===latest.boot_id&&p.reading_id===latest.id&&p.received_at===latest.received_at){
        const models=p.models_json?JSON.parse(p.models_json):{};
        const [a,b]=detectors.map(name=>models[name]?.label);
        if(![0,1].includes(a)||![0,1].includes(b)){
          return liveState('idle',p.state==='warming_up'?'Đang chờ đủ 16 mẫu':'Chưa có dự đoán',seq);
        }
        const mask=a+2*b;
        return liveState(mask===3?'both':mask?'one':'ok',alertLabels[mask],
          seq+' · Điểm / ngưỡng · '+detectors.map((name,i)=>(i?'LSTM ':'IF ')+precision(models[name].score)+' / '+precision(models[name].threshold)).join(' · '));
      }
      liveState('idle','Đang chờ dự đoán',seq);
      if(attempt<2)await new Promise(resolve=>setTimeout(resolve,350));
    }
  }catch{
    if(version===liveVersion)liveState('idle','Chưa nhận được dự đoán',seq);
  }
}

function renderAlerts(){
  const root=$('alertRows');
  root.replaceChildren();
  const total=alerts.length;
  const start=alertPage*pageSize;
  $('alertSummary').textContent=total.toLocaleString('vi-VN')+' mẫu vượt ngưỡng · Mới nhất trước';
  if(!total){
    const empty=root.insertRow().insertCell();
    empty.colSpan=6;
    empty.className='empty';
    empty.textContent=captureRows.some(r=>r.isolation_forest_label!=null||r.lstm_autoencoder_label!=null)?
      'Không có cảnh báo trong các mẫu đã đánh giá.':'Chưa có dự đoán trong lượt thu này.';
  }
  for(const row of alerts.slice(start,start+pageSize)){
    const tr=root.insertRow(),mask=alertMask(row);
    const add=value=>{const td=tr.insertCell();td.textContent=value;return td};
    add(new Date(row.received_at).toLocaleString('vi-VN'));
    add(row.sequence_number);
    add(fmt(row.temperature_c)+' °C');
    add(alertLabels[mask]).className=mask===3?'both':'one';
    for(const name of detectors){
      const p=row.prediction;
      const td=add(precision(p[name+'_score'])+' / '+precision(p[name+'_threshold']));
      if(row[name+'_label']===1)td.className='exceeded';
    }
  }
  $('alertPages').hidden=total<=pageSize;
  $('pageNumber').textContent='Trang '+(alertPage+1)+' / '+Math.ceil(total/pageSize);
  $('prevAlert').disabled=alertPage===0;
  $('nextAlert').disabled=start+pageSize>=total;
}

function clearCapture(){
  captureKey='';captureRows=[];alerts=[];alertPage=0;
  $('ifCount').textContent=$('lstmCount').textContent='—';
  $('scope').textContent='Lượt thu đã chọn';
  $('captureLink').hidden=true;
  renderAlerts();
}

async function loadCapture(key,params,session,health){
  const changed=captureKey!==key;
  const last=captureRows.at(-1);
  const pending=apiBase&&last&&!last.inference_state;
  if(changed||!last||pending||captureRows.length!==session.samples){
    // Repeat the unprocessed tail until the model worker has recorded its labels.
    const since=changed?0:pending?captureRows.findIndex(r=>!r.inference_state):captureRows.length;
    const query=new URLSearchParams(params);
    if(since>0)query.set('after_id',captureRows[since-1].id);
    const {readings}=await get('/api/hardware/capture?'+query);
    if(key!==$('session').value)return [];
    if(changed)alertPage=0;
    captureKey=key;
    captureRows=captureRows.slice(0,since).concat(readings);
    alerts=captureRows.filter(alertMask).reverse();
    detectors.forEach((name,i)=>{
      const field=name+'_label';
      const scored=captureRows.filter(r=>r[field]!=null).length;
      const count=alerts.filter(r=>r[field]===1).length;
      $(i?'lstmCount':'ifCount').textContent=scored?count.toLocaleString('vi-VN')+' / '+scored.toLocaleString('vi-VN'):'—';
    });
    $('captureLink').href='/hardware/model/capture?'+params;
    $('captureLink').hidden=!apiBase;
    renderAlerts();
  }
  const current=health.device_connected&&health.latest&&sessionKey(health.latest)===key;
  $('scope').textContent=(current?'Đang thu':'Đã lưu')+' · Mẫu cảnh báo / đã đánh giá';
  return captureRows;
}

document.getElementById('prevAlert').onclick=()=>{alertPage--;renderAlerts()};
document.getElementById('nextAlert').onclick=()=>{alertPage++;renderAlerts()};