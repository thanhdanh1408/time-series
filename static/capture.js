(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const params=new URLSearchParams(location.search);
  const device_id=params.get('device_id'),boot_id=params.get('boot_id');
  const query=new URLSearchParams({device_id,boot_id});
  const number=n=>n.toLocaleString('vi-VN');
  const date=t=>new Date(t).toLocaleString('vi-VN');
  const measurement=v=>v==null?'—':v.toFixed(2);
  const models=[['isolation_forest_label','Isolation Forest'],['lstm_autoencoder_label','LSTM Autoencoder']];
  const pageSize=100;
  let readings=[],entries=[],expanded=false,page=0;

  function cell(row,value){
    const td=row.insertCell();
    td.textContent=value??'—';
    return td;
  }
  function eventText(event){
    const names={gap_observed:'Thiếu bản tin',out_of_order:'Sai thứ tự',duplicate:'Bản tin trùng',conflicting_message:'Bản tin xung đột'};
    let message=event.detail;
    if(['gap_observed','out_of_order'].includes(event.kind)){
      try{
        const data=JSON.parse(message);
        message='Seq '+data.previous_highest+' → '+data.received_sequence;
      }catch{}
    }
    return (names[event.kind]||event.kind)+' · '+message;
  }
  function renderLog(){
    const start=expanded?page*pageSize:0;
    const end=Math.min(entries.length,start+(expanded?pageSize:5));
    $('entries').replaceChildren();
    for(const item of entries.slice(start,end)){
      const row=$('entries').insertRow();
      cell(row,date(item.time));
      if(item.event){
        row.className='event';
        cell(row,eventText(item.event)).colSpan=10;
        continue;
      }
      const r=item.reading;
      cell(row,r.sequence_number);
      cell(row,measurement(r.temperature_c));
      cell(row,measurement(r.humidity_pct));
      cell(row,({ok:'Bình thường',read_error:'Lỗi đọc',not_found:'Không tìm thấy'})[r.sensor_status]||r.sensor_status);
      const prediction=r.prediction;
      for(const [key] of models){
        const model=key.slice(0,-6);
        const td=cell(row,r[key]===1?'1 · Cảnh báo':r[key]===0?'0 · Trong ngưỡng':'—');
        if(r[key]===1)td.className='alarm';
        if(r[key]==null)continue;
        const scores=document.createElement('small');
        scores.textContent=[prediction[model+'_score'],prediction[model+'_threshold']]
          .map(x=>x==null?'—':x.toPrecision(5)).join(' / ');
        td.append(scores);
      }
      cell(row,({ok:'Đã dự đoán',warming_up:'Đang khởi động',warmup:'Đang khởi động'})[r.inference_state]||r.inference_state);
      const roles={background_train_validation:'Huấn luyện / xác thực',prospective_background:'Sau huấn luyện'};
      cell(row,roles[prediction.evaluation_role]||prediction.evaluation_role);
      cell(row,r.wifi_rssi_dbm);
    }
    $('summary').textContent=(expanded?number(start+1)+'–'+number(end)+' / '+number(entries.length)+' mục':end+' mục mới nhất trong '+number(entries.length)+' mục')+' · — là chưa có dự đoán hoặc số đo';
    $('toggle').textContent=expanded?'Thu gọn':'Xem tất cả log';
    $('toggle').setAttribute('aria-expanded',String(expanded));
    $('pages').hidden=!expanded||entries.length<=pageSize;
    $('current').textContent='Trang '+(page+1)+' / '+Math.ceil(entries.length/pageSize);
    $('prev').disabled=page===0;
    $('next').disabled=end===entries.length;
  }
  function changePage(delta){
    page+=delta;
    renderLog();
    $('log').scrollIntoView({block:'start'});
  }
  $('prev').onclick=()=>changePage(-1);
  $('next').onclick=()=>changePage(1);
  $('toggle').onclick=()=>{expanded=!expanded;page=0;renderLog()};
  function setupZoom(id){
    const graph=$(id);
    if(graph.previousElementSibling?.classList.contains('chart-tools'))return;
    const tools=document.createElement('div');
    tools.className='chart-tools';
    tools.setAttribute('role','group');
    tools.setAttribute('aria-label','Điều khiển biểu đồ');
    const lens=sign=>'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6 M6 10h8'+(sign==='+'?' M10 6v8':'')+'"/></svg>';
    const add=(title,icon,callback)=>{
      const button=document.createElement('button');
      button.type='button';button.title=title;button.setAttribute('aria-label',title);
      button.innerHTML=icon;
      button.onclick=callback;
      tools.append(button);
      return button;
    };
    function zoom(factor){
      const axis=graph._fullLayout.xaxis;
      // Plotly date ranges are wall-clock strings. Keep their clock unchanged.
      const millis=value=>Date.parse(String(value).replace(' ','T').replace(/Z$/,'')+'Z');
      const start=millis(axis.range[0]),end=millis(axis.range[1]);
      const center=(start+end)/2,half=(end-start)*factor/2;
      Plotly.relayout(graph,{'xaxis.range':[new Date(center-half).toISOString().slice(0,-1),new Date(center+half).toISOString().slice(0,-1)],'xaxis.autorange':false});
    }
    add('Phóng to',lens('+'),()=>zoom(.5));
    add('Thu nhỏ',lens('-'),()=>zoom(2));
    const select=add('Kính lúp · Kéo chọn vùng','⌕ <span>Chọn vùng</span>',()=>setMode('zoom'));
    const pan=add('Kéo di chuyển biểu đồ','↔ <span>Di chuyển</span>',()=>setMode('pan'));
    add('Xem toàn bộ dữ liệu','⟲ <span>Toàn bộ</span>',()=>{
      Plotly.relayout(graph,{'xaxis.autorange':true,'yaxis.autorange':true});
      setMode('zoom');
    });
    function setMode(mode){
      Plotly.relayout(graph,{dragmode:mode});
      select.setAttribute('aria-pressed',String(mode==='zoom'));
      pan.setAttribute('aria-pressed',String(mode==='pan'));
    }
    select.setAttribute('aria-pressed','true');
    pan.setAttribute('aria-pressed','false');
    graph.before(tools);
  }
  const chartOptions={responsive:true,displayModeBar:false,scrollZoom:false,doubleClick:'reset',showTips:false};
  function drawScores(){
    const traces=models.map(([key,name],index)=>{
      const model=key.slice(0,-6);
      const x=[],y=[],text=[];
      let previous=null;
      for(const r of readings){
        const time=Date.parse(r.received_at);
        const score=r.prediction[model+'_score'],threshold=r.prediction[model+'_threshold'];
        if(previous && r.sequence_number!==previous.sequence_number+1){
          x.push(time);y.push(null);text.push('');
        }
        x.push(time);
        y.push(score!=null&&threshold>0?score/threshold:null);
        text.push(date(r.received_at)+' · Seq '+r.sequence_number);
        previous=r;
      }
      return {name,x,y,text,type:'scatter',mode:'lines+markers',connectgaps:false,
        marker:{size:readings.length<100?5:2},
        line:{color:index?'#DC3545':'#F08C00',width:1.7,dash:index?'dash':'solid'},
        hovertemplate:'%{text}<br>'+name+' · %{y:.4f}<extra></extra>'};
    });
    if(!traces.some(t=>t.y.some(value=>value!=null))){
      $('scores').textContent='Chưa có dự đoán cho lượt thu này.';
      return;
    }
    const ticks=[...new Set(traces[0].x.filter((_,i)=>i%Math.ceil(readings.length/5)===0))];
    Plotly.newPlot('scores',traces,{
      height:260,margin:{l:46,r:24,t:10,b:68},hovermode:'x',
      font:{family:'Segoe UI, sans-serif',size:11,color:'#536475'},
      legend:{orientation:'h',y:-0.2},xaxis:{type:'date',tickformat:'%H:%M:%S',nticks:5,showgrid:false},
      yaxis:{rangemode:'tozero',gridcolor:'#e6ebec',zeroline:false},
      shapes:[{type:'line',xref:'paper',x0:0,x1:1,y0:1,y1:1,line:{color:'#a44934',width:1.4,dash:'dot'}}]
    },chartOptions).then(()=>setupZoom('scores'));
  }
  function drawTemperature(){
    const palette={line:'#00594F',if:'#F08C00',lstm:'#DC3545',both:'#8750BF'};
    const labelTime=t=>date(t);
    const traces=[{
      name:'Số đo nhiệt độ',type:'scatter',mode:'lines',
      x:[],y:[],text:[],connectgaps:false,
      line:{color:palette.line,width:2},
      hovertemplate:'%{text}<br>Nhiệt độ %{y:.2f} °C<extra>Số đo</extra>'
    }];
    let previous=null;
    for(const r of readings){
      const time=Date.parse(r.effective_timestamp);
      if(previous&&(r.sequence_number!==previous.sequence_number+1||
          time-Date.parse(previous.effective_timestamp)>3*r.sample_interval_ms)){
        traces[0].x.push(time);traces[0].y.push(null);traces[0].text.push('');
      }
      traces[0].x.push(time);
      traces[0].y.push(r.sensor_status==='ok'?r.temperature_c:null);
      traces[0].text.push(labelTime(r.effective_timestamp)+' · Seq '+r.sequence_number);
      previous=r;
    }
    for(const [mask,name,color,symbol] of [
      [1,'IF cảnh báo',palette.if,'circle'],
      [2,'LSTM cảnh báo',palette.lstm,'circle'],
      [3,'Cả hai cảnh báo',palette.both,'diamond']
    ]){
      const points=readings.filter(r=>r.sensor_status==='ok'&&r.temperature_c!=null&&
        (Number(r.isolation_forest_label===1)+2*Number(r.lstm_autoencoder_label===1))===mask);
      traces.push({
        name,type:'scatter',mode:'markers',
        x:points.length?points.map(r=>Date.parse(r.effective_timestamp)):[null],
        y:points.length?points.map(r=>r.temperature_c):[null],
        showlegend:true,visible:points.length?true:'legendonly',
        text:points.map(r=>labelTime(r.effective_timestamp)+' · Seq '+r.sequence_number),
        marker:{color,symbol,size:mask===3?7:5,opacity:.85,line:{color:'white',width:.5}},
        hovertemplate:'%{text}<br>Nhiệt độ %{y:.2f} °C<extra>'+name+'</extra>'
      });
    }
    const times=readings.map(r=>Date.parse(r.effective_timestamp));
    const ticks=times.filter((_,i)=>i%Math.ceil(times.length/($('temperaturePlot').clientWidth<500?3:6))===0);
    Plotly.react('temperaturePlot',traces,{
      height:315,margin:{l:52,r:20,t:12,b:40},
      font:{family:'Segoe UI, sans-serif',size:12,color:'#536475'},
      hovermode:'closest',showlegend:true,
      legend:{orientation:'h',y:1.2,x:0,font:{size:12},itemclick:'toggle',itemdoubleclick:'toggleothers'},
      xaxis:{type:'date',tickformat:'%H:%M:%S',nticks:$('temperaturePlot').clientWidth<500?3:6,showgrid:false,zeroline:false,tickangle:0},
      yaxis:{gridcolor:'#e6ebec',zeroline:false,tickformat:'.2f',title:{text:'°C'}},
      uirevision:'capture'
    },chartOptions).then(()=>setupZoom('temperaturePlot'));
  }
  function drawHumidity(){
    const x=[],y=[],text=[];
    let previous=null;
    for(const r of readings){
      const time=Date.parse(r.effective_timestamp);
      if(previous&&(r.sequence_number!==previous.sequence_number+1||
          time-Date.parse(previous.effective_timestamp)>3*r.sample_interval_ms)){
        x.push(time);y.push(null);text.push('');
      }
      x.push(time);y.push(r.sensor_status==='ok'?r.humidity_pct:null);
      text.push(date(r.effective_timestamp)+' · Seq '+r.sequence_number);
      previous=r;
    }
    Plotly.react('humidityPlot',[{
      x,y,text,name:'Độ ẩm',type:'scatter',mode:'lines',connectgaps:false,
      line:{color:'#18A9ED',width:2},
      hovertemplate:'%{text}<br>Độ ẩm %{y:.2f} %RH<extra></extra>'
    }],{
      height:280,margin:{l:52,r:20,t:12,b:40},
      font:{family:'Segoe UI, sans-serif',size:12,color:'#536475'},
      xaxis:{type:'date',tickformat:'%H:%M:%S',nticks:$('humidityPlot').clientWidth<500?3:6,showgrid:false},
      yaxis:{gridcolor:'#e6ebec',zeroline:false,title:{text:'%RH'}},uirevision:'capture'
    },chartOptions).then(()=>setupZoom('humidityPlot'));
  }
  function draw(){
    drawTemperature();
    drawHumidity();
  }
  function range(key,unit){
    let low=Infinity,high=-Infinity;
    for(const row of readings){
      if(row.sensor_status!=='ok'||row[key]==null)continue;
      low=Math.min(low,row[key]);high=Math.max(high,row[key]);
    }
    return low===Infinity?'Không có số đo hợp lệ':'Thấp nhất '+measurement(low)+' '+unit+' · Cao nhất '+measurement(high)+' '+unit;
  }
  async function load(){
    if(!device_id||!boot_id)throw Error('Thiếu thông tin lượt thu.');
    const response=await fetch('/hardware/api/hardware/capture?'+query,{cache:'no-store'});
    if(!response.ok)throw Error(response.status===404?'Không tìm thấy lượt thu.':'Không tải được dữ liệu.');
    const data=await response.json();
    readings=data.readings;
    const first=readings[0],last=readings.at(-1);
    $('title').textContent='Lượt thu · '+date(first.received_at);
    document.title=$('title').textContent+' | ESP32–SHT31';
    $('meta').textContent=device_id+' · '+boot_id+' · '+number(readings.length)+' mẫu · Mẫu cuối '+date(last.received_at);
    $('csv').href='/hardware/api/hardware/export?'+query;
    $('xlsx').href=$('csv').href+'&format=xlsx';
    const versions=[...new Set(readings.map(r=>r.prediction.model_version).filter(Boolean))];
    $('predictionsCsv').href='/hardware/model/api/model/export?'+query;
    $('predictionsCsv').hidden=!readings.some(r=>r.inference_state);
    $('files').hidden=$('content').hidden=false;
    $('temperatureRange').textContent=range('temperature_c','°C');
    $('humidityRange').textContent=range('humidity_pct','%RH');
    $('valid').textContent=number(readings.filter(r=>r.sensor_status==='ok').length)+' mẫu hợp lệ · '+number(data.events.length)+' sự kiện'+(versions.length?' · '+versions.join(', '):'');
    for(const [key,name] of models){
      const total=readings.filter(r=>r[key]===0||r[key]===1).length;
      const alarms=readings.filter(r=>r[key]===1).length;
      const tr=$('models').insertRow();
      const rate=total?(alarms/total).toLocaleString('vi-VN',{style:'percent',minimumFractionDigits:2}):'—';
      for(const value of [name,number(total),number(alarms),rate])cell(tr,value);
    }
    entries=readings.map(reading=>({time:reading.received_at,reading})).reverse()
      .concat(data.events.map(event=>({time:event.created_at,event})))
      .sort((a,b)=>Date.parse(b.time)-Date.parse(a.time));
    renderLog();
    draw();

    drawScores();
  }
  load().catch(e=>{$('meta').textContent=e.message});
})();