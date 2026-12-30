function plotSensor(id,key,rows){
 const color=getComputedStyle(document.getElementById(id)).getPropertyValue('--reading-line').trim();
 const canvas=document.getElementById(id),rect=canvas.getBoundingClientRect(),ratio=Math.min(devicePixelRatio||1,2);canvas.width=Math.max(1,rect.width*ratio);canvas.height=230*ratio;const c=canvas.getContext('2d');c.scale(ratio,ratio);const W=rect.width,H=230,p={l:45,r:12,t:14,b:35};
 c.clearRect(0,0,W,H);c.font='10px Segoe UI';const valid=rows.filter(r=>r[key]!==null&&r.sensor_status==='ok');
 if(!valid.length){c.fillStyle='#8b9b9f';c.textAlign='center';c.fillText('Chưa có số đo hợp lệ',W/2,H/2);return;}
 let low=Infinity,high=-Infinity;for(const r of valid){low=Math.min(low,r[key]);high=Math.max(high,r[key]);}const pad=Math.max((high-low)*.15,key==='temperature_c'?.2:1);low-=pad;high+=pad;
 const x0=Date.parse(rows[0].effective_timestamp),x1=Math.max(x0+1000,Date.parse(rows.at(-1).effective_timestamp));
 const x=r=>p.l+(Date.parse(r.effective_timestamp)-x0)/(x1-x0)*(W-p.l-p.r),y=v=>H-p.b-(v-low)/(high-low)*(H-p.t-p.b);
 c.textAlign='right';for(let i=0;i<5;i++){const value=low+(high-low)*i/4,Y=y(value);c.strokeStyle='#e8eeee';c.beginPath();c.moveTo(p.l,Y);c.lineTo(W-p.r,Y);c.stroke();c.fillStyle='#7d9096';c.fillText(value.toFixed(1),p.l-7,Y+3);}
 c.strokeStyle=color;c.lineJoin='round';c.lineWidth=2;c.beginPath();let previous=null;for(const r of rows){if(r[key]===null||r.sensor_status!=='ok'){previous=null;continue;}const gap=previous&&((r.sequence_number!==previous.sequence_number+1)||(Date.parse(r.effective_timestamp)-Date.parse(previous.effective_timestamp)>3*r.sample_interval_ms));if(!previous||gap)c.moveTo(x(r),y(r[key]));else c.lineTo(x(r),y(r[key]));previous=r;}c.stroke();
 if(valid.length===1){c.fillStyle=color;c.beginPath();c.arc(x(valid[0]),y(valid[0][key]),3,0,Math.PI*2);c.fill();}
 if(key==='temperature_c'){
   // In dense traces, prioritize a joint alarm when multiple points share a pixel.
   const marks=new Map();
   for(const r of valid){
     const a=r.isolation_forest_label===1,b=r.lstm_autoencoder_label===1;
     if(!a&&!b)continue;
     const px=x(r),py=y(r[key]),bin=Math.round(px/6)+'/'+Math.round(py/6);
     if(!marks.has(bin)||(a&&b))marks.set(bin,{px,py,both:a&&b});
   }
   c.save();c.lineWidth=1;c.strokeStyle='#fff';
   for(const {px,py,both} of marks.values()){
     c.fillStyle=both?'#981b38':'#e28a08';
     c.beginPath();
     if(both){c.moveTo(px,py-5);c.lineTo(px+5,py);c.lineTo(px,py+5);c.lineTo(px-5,py);c.closePath()}
     else c.arc(px,py,4,0,Math.PI*2);
     c.fill();c.stroke();
   }
   c.restore();
 }
 c.fillStyle='#7d9096';c.textAlign='left';c.fillText(new Date(x0).toLocaleTimeString('vi-VN'),p.l,H-10);c.textAlign='right';c.fillText(new Date(x1).toLocaleTimeString('vi-VN'),W-p.r,H-10);
}
