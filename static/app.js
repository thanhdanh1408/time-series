'use strict';
const $=id=>document.getElementById(id);
let catalog=null,experiment=null,currentRun='',runs=[],busy=false,lastSignature='',lastView=[];
const names={isolation_forest:'Isolation Forest',lstm_autoencoder:'LSTM Autoencoder'};
const scenarios={baseline:'Dữ liệu nền',mixed:'Hỗn hợp',positive_spike:'Đột biến tăng',negative_spike:'Đột biến giảm',level_shift:'Dịch mức',drift:'Trôi dần',stuck_at:'Đứng yên'};
const fmt=(v,n=3)=>Number(v).toLocaleString('vi-VN',{maximumFractionDigits:n});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,options){const r=await fetch(path,{...options,signal:AbortSignal.timeout(10000)});if(!r.ok){let t;try{t=(await r.json()).detail}catch{t=r.statusText}throw new Error(typeof t==='string'?t:JSON.stringify(t))}return r.json()}
const plotLayout={paper_bgcolor:'transparent',plot_bgcolor:'transparent',font:{family:'Segoe UI,Arial',size:10,color:'#8290a2'},margin:{l:44,r:15,t:15,b:35},xaxis:{gridcolor:'#f0f3f7',showgrid:false,zeroline:false},yaxis:{gridcolor:'#eef2f6',zeroline:false},showlegend:false,hovermode:'x unified',uirevision:'keep'};
const plotConfig={responsive:true,displayModeBar:false};
const labelFields=['y_true','label_background','label_positive_spike','label_negative_spike','label_level_shift','label_drift','label_stuck_at'];

function drawLabels(points){
  const cell=value=>value===1?'<td><span class="badge">1</span></td>':`<td>${value===0?'0':'—'}</td>`;
  $('labelRows').innerHTML=points.length?points.slice(-50).reverse().map(point=>{
    const timestamp=new Date(point.timestamp).toLocaleString('vi-VN',{timeZone:'UTC'});
    const labels=labelFields.map(field=>cell(point.reference[field])).join('');
    const predictions=Object.keys(names).map(model=>cell(point.models[model]?.label)).join('');
    return `<tr><td>${esc(timestamp)}</td><td>${fmt(point.value,2)}</td>${labels}${predictions}</tr>`;
  }).join(''):'<tr><td colspan="11" class="empty-cell">Chưa có dữ liệu cho thiết bị này.</td></tr>';
}

async function drawSeries(rows){
  if(!rows.length){lastView=[];drawLabels(lastView);for(const id of ['flowChart','scoreChart']){if($(id)._fullLayout)Plotly.purge($(id));$(id).replaceChildren()}$('flowChart').innerHTML='<div class="empty">Đang chờ dữ liệu của phiên…</div>';$('anomalyCount').textContent='0';$('windowState').textContent='Đang chờ dữ liệu';return}
  if(!$('flowChart')._fullLayout)$('flowChart').replaceChildren();
  const mapped=new Map();for(const row of rows){let p=mapped.get(row.id);if(!p){p={timestamp:row.timestamp,value:row.value,state:row.state,sequence:row.sequence_number,reference:Object.fromEntries(labelFields.map(field=>[field,row[field]])),models:{}};mapped.set(row.id,p)}if(row.model)p.models[row.model]=row}
  lastView=[...mapped.values()];const x=lastView.map(r=>r.timestamp),y=lastView.map(r=>r.value);
  drawLabels(lastView);
  const traces=[{x,y,type:'scatter',mode:x.length===1?'lines+markers':'lines',name:'Lưu lượng',line:{color:getComputedStyle(document.documentElement).getPropertyValue('--primary').trim(),width:1.7},fill:'tozeroy',fillcolor:'rgba(1,121,111,.05)'}];
  const scoreTraces=[];let anomalies=0;
  for(const [model,color]of [['isolation_forest','#a44934'],['lstm_autoencoder','#4c7296']]){
    const points=lastView.filter(r=>r.models[model]?.label===1);anomalies+=points.length;
    traces.push({x:points.map(p=>p.timestamp),y:points.map(p=>p.value),mode:'markers',type:'scatter',name:names[model],marker:{color,size:6,symbol:model==='isolation_forest'?'circle':'diamond'}});
    scoreTraces.push({x,y:lastView.map(p=>p.models[model]?p.models[model].score/p.models[model].threshold:null),mode:'lines',name:names[model],line:{color,width:1.3}})
  }
  await Plotly.react('flowChart',traces,{...plotLayout,uirevision:undefined,xaxis:{...plotLayout.xaxis,autorange:true},yaxis:{...plotLayout.yaxis,autorange:true,title:{text:'Xe / 5 phút',font:{size:10}}}},plotConfig);
  await Plotly.react('scoreChart',scoreTraces,{...plotLayout,uirevision:undefined,xaxis:{...plotLayout.xaxis,autorange:true},yaxis:{...plotLayout.yaxis,autorange:true},shapes:[{type:'line',xref:'paper',x0:0,x1:1,y0:1,y1:1,line:{color:'#a3aebd',width:1,dash:'dash'}}]},plotConfig);
  $('anomalyCount').textContent=fmt(anomalies,0);
  const last=lastView.at(-1);$('windowState').textContent=last?`${lastView.length} điểm · ${last.state==='warming_up'?`Đang tích lũy cửa sổ (${lastView.length}/${Math.max(...catalog.config.window_candidates)})`:last.state}`:'Đang chờ dữ liệu';
  const node=$('flowChart');node.removeAllListeners?.('plotly_click');node.on('plotly_click',event=>{const timestamp=event.points[0].x;const point=lastView.find(p=>p.timestamp===timestamp||new Date(p.timestamp).getTime()===new Date(timestamp).getTime());if(point){$('pointDetails').textContent=JSON.stringify(point,null,2);$('pointDialog').showModal()}})
}

async function refresh(){
  if(busy)return;busy=true;
  try{
    const [health,list]=await Promise.all([api('/api/health'),api('/api/runs')]);runs=list;
    $('connectionDot').classList.toggle('online',health.mqtt_connected);$('connectionText').textContent=health.status==='ready'?'MQTT đang kết nối':'Đang kết nối MQTT';
    if($('controlMessage').dataset.connectionError==='1'){$('controlMessage').textContent='';$('controlMessage').dataset.connectionError='0'}
    $('queueCount').textContent=fmt(health.queue_depth,0);$('clock').textContent=new Date().toLocaleTimeString('vi-VN');
    if(!currentRun&&runs.length)currentRun=runs[0].id;
    const options=runs.map(r=>`<option value="${esc(r.id)}">${esc(scenarios[r.scenario]||r.scenario)} · ${r.id.slice(0,8)} · ${esc(r.status)}</option>`).join('');
    $('runSelect').innerHTML=options||'<option value="">Chưa có phiên</option>';$('runSelect').value=currentRun;
    const active=runs.find(r=>['publishing','draining'].includes(r.status));$('startButton').disabled=!!active||health.status!=='ready';$('stopButton').disabled=!active;
    const r=runs.find(r=>r.id===currentRun);
    if(r){
      $('stored').textContent=fmt(r.stored,0);$('progress').textContent=`${fmt(r.published,0)} đã phát / ${fmt(r.total_expected,0)} dự kiến`;
      $('replayChip').textContent=(active?.status||'idle').toUpperCase();$('runState').textContent=r.status==='complete'?'Phiên đã hoàn thành':r.status;
      $('runDetails').innerHTML=`<b>${esc(r.id.slice(0,16))}</b><br>Trạng thái: ${esc(r.status)}<br>Bản tin trùng đã loại: ${r.duplicates}<br>Lỗi: ${r.errors} · Đang xử lý: ${r.pending}<br>${esc(r.detail)}`;
      $('exportLink').classList.remove('disabled');$('exportLink').href='/api/export/'+encodeURIComponent(currentRun);
      $('excelLink').href=$('exportLink').href+'?format=xlsx';
      $('excelLink').setAttribute('aria-disabled','false');
      const signature=[r.id,r.stored,r.pending,r.status,$('deviceSelect').value].join('|');
      if(signature!==lastSignature){
        const [data,alerts,events]=await Promise.all([api(`/api/series?run_id=${currentRun}&device_id=${$('deviceSelect').value}&limit=3399`),api(`/api/alerts?run_id=${currentRun}&device_id=${$('deviceSelect').value}&limit=50`),api('/api/events?run_id='+currentRun)]);
        await drawSeries(data);lastSignature=signature;
        $('alertRows').innerHTML=alerts.length?alerts.map(a=>`<tr><td>${esc(new Date(a.timestamp).toLocaleString('vi-VN',{timeZone:'UTC'}))} UTC</td><td>${esc(names[a.model])}</td><td>${fmt(a.value,1)}</td><td>${fmt(a.score,5)}</td><td>${fmt(a.threshold,5)}</td><td><span class="badge">Bất thường</span></td></tr>`).join(''):'<tr><td colspan="6" class="empty-cell">Chưa có cảnh báo cho thiết bị này.</td></tr>';
        $('eventList').innerHTML=events.length?events.map(e=>`<div class="event"><b>${esc(e.kind)}</b><br>${esc(e.message.split('\n')[0].slice(0,180))}<br><small>${esc(new Date(e.created_at).toLocaleTimeString('vi-VN'))}</small></div>`).join(''):'<p class="subtle">Chưa có sự kiện hoặc lỗi trong phiên.</p>'
      }
    }
  }catch(e){$('connectionText').textContent='Mất kết nối API';$('connectionDot').classList.remove('online');$('controlMessage').textContent=e.message;$('controlMessage').dataset.connectionError='1'}finally{busy=false}
}

function drawMetrics(){
  if(!experiment)return;
  const rows=experiment.test.filter(r=>r.scenario===$('metricScenario').value);
  $('metricRows').innerHTML=rows.map(r=>`<tr><td>${esc(r.device_id)}</td><td>${esc(names[r.model])}</td><td>${fmt(r.precision)}</td><td>${fmt(r.recall)}</td><td><b>${fmt(r.f1)}</b></td><td>${r.tp}</td><td>${r.fp}</td><td>${r.fn}</td></tr>`).join('');
  const selected=$('comparisonDevice').value;
  drawModelComparison('simulationComparison',rows.filter(r=>r.device_id===selected));
  $('comparisonScope').textContent=selected+' · '+(scenarios[$('metricScenario').value]||$('metricScenario').value)+' · Nhãn lỗi chèn, tập test offline';
  const d=$('deviceSelect').value;for(const [id,suffix]of [['scoreFigure','scores'],['lossFigure','loss'],['confusionFigure','confusion']])$(id).src=`/figures/${d}_${suffix}.png`
}

async function init(){
  try{
    catalog=await api('/api/catalog');
    const context=catalog.experiment;
    $('experimentContext').textContent=`Đợt: ${context.id} · ${context.kind==='imported_baseline'?'Kế thừa kết quả offline baseline; các phiên MQTT được ghi mới.':'Thực nghiệm phát triển riêng; kết quả test là đánh giá khám phá.'}`;
    $('deviceSelect').innerHTML=catalog.manifest.profiles.map(p=>`<option value="${p.device_id}">${p.device_id}</option>`).join('');
    $('comparisonDevice').innerHTML=$('deviceSelect').innerHTML;
    $('metricScenario').innerHTML=catalog.scenarios.map(s=>`<option value="${s}" ${s==='mixed'?'selected':''}>${esc(scenarios[s]||s)}</option>`).join('');
    const m=catalog.manifest;
    const fields=[['Tập dữ liệu',m.dataset],['Kích thước gốc',m.shape.join(' × ')],['Tập con',m.profiles.map(p=>p.device_id).join(', ')],['Chu kỳ','5 phút / điểm'],['Tệp gốc',`${fmt(m.raw_bytes/1024/1024,1)} MB`],['SHA256',m.raw_sha256],['Nguồn tải',m.source_url],['Timestamp',m.timestamp_policy],['Quan hệ paper 43',m.paper43_relation],['Chất lượng',m.quality[0].policy]];
    $('datasetDetails').innerHTML=fields.map(([k,v])=>`<div class="dataset-field"><span>${esc(k)}</span><div class="${k==='SHA256'?'hash':''}">${esc(v)}</div></div>`).join('');
    await refresh();setInterval(refresh,1200);
    try{experiment=await api('/api/experiments');drawMetrics()}catch(e){$('comparisonScope').textContent='Chưa tải được kết quả offline: '+e.message}
  }catch(e){$('controlMessage').textContent=e.message}
}

document.querySelectorAll('.nav').forEach(b=>b.addEventListener('click',()=>{document.querySelectorAll('.nav,.tab').forEach(x=>x.classList.remove('active'));b.classList.add('active');$(b.dataset.tab).classList.add('active');$('pageTitle').textContent={monitor:'Giám sát bất thường',experiments:'Kết quả mô hình',dataset:'Dữ liệu & phương pháp'}[b.dataset.tab];window.dispatchEvent(new Event('resize'))}));
$('startButton').addEventListener('click',async()=>{try{$('startButton').disabled=true;$('controlMessage').textContent='Đang khởi tạo phiên…';const r=await api('/api/replay',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario:$('scenarioSelect').value,fault:$('faultSelect').value,ticks:Number($('tickInput').value),interval:Number($('intervalInput').value)})});currentRun=r.run_id;$('evaluation').textContent='';$('controlMessage').textContent='Đã bắt đầu phiên '+r.run_id.slice(0,8);lastSignature='';await refresh()}catch(e){$('controlMessage').textContent=e.message;$('startButton').disabled=false}});
$('stopButton').addEventListener('click',async()=>{try{await api('/api/replay/stop',{method:'POST'});$('controlMessage').textContent='Đang dừng và xử lý nốt bản tin đã gửi…'}catch(e){$('controlMessage').textContent=e.message}});
$('deviceSelect').addEventListener('change',()=>{lastSignature='';refresh();drawMetrics()});
$('runSelect').addEventListener('change',()=>{currentRun=$('runSelect').value;lastSignature='';$('evaluation').textContent='';refresh()});
$('refreshButton').addEventListener('click',()=>{lastSignature='';refresh()});
$('metricScenario').addEventListener('change',drawMetrics);
$('comparisonDevice').addEventListener('change',drawMetrics);
$('evaluateButton').addEventListener('click',async()=>{if(!currentRun)return;try{$('evaluation').textContent='Đang đối chiếu…';const e=await api('/api/evaluate/'+currentRun);$('evaluation').innerHTML=e.metrics.length?e.metrics.filter(r=>r.device_id===$('deviceSelect').value).map(r=>`<div class="eval-row"><b>${esc(names[r.model])}</b><br>F1 ${fmt(r.f1)} · P ${fmt(r.precision)} · R ${fmt(r.recall)}<br>Inference p95 ${fmt(r.latency_p95_ms,1)} ms<br>Khớp nhãn offline ${fmt(r.offline_label_agreement*100,1)}%${r.parity_expected?'':' · có khoảng thiếu'}</div>`).join(''):'Chưa đủ cửa sổ hợp lệ để đánh giá.'}catch(e){$('evaluation').textContent=e.message}});
$('closeDialog').addEventListener('click',()=>$('pointDialog').close());
init();
