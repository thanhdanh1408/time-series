'use strict';
function drawModelComparison(id,rows){
  const root=document.getElementById(id);
  if(root._fullLayout)Plotly.purge(root);
  root.replaceChildren();
  if(!rows.length){root.textContent='Chưa có kết quả đánh giá cho lựa chọn này.';return}
  const labels=['Accuracy','Precision','Recall','F1'];
  const colors=['#F08C00','#DC3545'];
  const summary=document.createElement('div');
  summary.className='comparison-values';
  const traces=['isolation_forest','lstm_autoencoder'].map((name,index)=>{
    const r=rows.find(row=>row.model===name);
    const title=index?'LSTM Autoencoder':'Isolation Forest';
    if(!r)return null;
    const {tp,tn,fp,fn}=r,total=tp+tn+fp+fn;
    const values=[total?(tp+tn)/total:null,tp+fp?tp/(tp+fp):null,tp+fn?tp/(tp+fn):null,2*tp+fp+fn?2*tp/(2*tp+fp+fn):null];
    const text=values.map(v=>v==null?'—':v.toLocaleString('vi-VN',{style:'percent',minimumFractionDigits:2}));
    const line=document.createElement('p');
    line.textContent=title+' · '+labels.map((label,i)=>label+' '+text[i]).join(' · ')+' · N='+total.toLocaleString('vi-VN');
    summary.append(line);
    return {name:title,type:'bar',x:labels,y:values,marker:{color:colors[index]},text,textposition:'auto',cliponaxis:false,
      hovertemplate:title+'<br>%{x}: %{text}<extra></extra>'};
  }).filter(Boolean);
  const chart=document.createElement('div');
  root.append(chart,summary);
  Plotly.newPlot(chart,traces,{
    height:320,barmode:'group',bargap:.3,
    margin:{l:48,r:15,t:22,b:72},font:{family:'Segoe UI, sans-serif',size:12,color:'#536475'},
    yaxis:{range:[0,1.12],tickformat:'.0%',gridcolor:'#e6ebec',fixedrange:true},
    xaxis:{fixedrange:true},legend:{orientation:'h',y:-.2},
    annotations:traces.some(t=>t.y.includes(null))?[{text:'— Chỉ số chưa xác định do không có mẫu hoặc dự đoán dương',xref:'paper',yref:'paper',x:0,y:1.12,showarrow:false,font:{size:10}}]:[]
  },{responsive:true,displayModeBar:false});
}
