(() => {
  const note=document.getElementById('physicalComparisonNote');
  const select=document.getElementById('physicalEvaluation');
  const query=new URLSearchParams(location.search);
  const params=new URLSearchParams();
  if(query.get('device_id')&&query.get('boot_id')){
    params.set('device_id',query.get('device_id'));params.set('boot_id',query.get('boot_id'));
  }
  async function load(){
    try{
      const response=await fetch('/hardware/model/api/model/comparison?'+params,{cache:'no-store'});
      if(!response.ok)throw Error('HTTP '+response.status);
      const {evaluations}=await response.json();
      if(!evaluations.length){
        note.textContent='Lượt thu chưa có đủ nhãn tham chiếu để tính Accuracy, Precision, Recall và F1. Cần ghi lại các khoảng nền và tác động có thời gian xác định. Tỷ lệ cảnh báo được hiển thị riêng trong kết quả lượt thu.';
        if(!params.size)note.textContent='Chưa có lượt thu có đủ nhãn tham chiếu để so sánh hai mô hình.';
        return;
      }
      for(const [index,item] of evaluations.entries()){
        const option=document.createElement('option');
        option.value=index;
        option.textContent=new Date(item.start).toLocaleString('vi-VN')+' · '+item.boot_id.slice(0,8);
        select.append(option);
      }
      select.hidden=evaluations.length===1;
      function render(){
        const item=evaluations[Number(select.value)||0];
        note.textContent=item.device_id+' · '+new Date(item.start).toLocaleString('vi-VN')+' · '+item.scored+' mẫu có nhãn. Đánh giá độ khớp pha thao tác theo nhật ký cũ, loại 5 giây ở đầu/cuối pha và bỏ qua pha phục hồi.';
        drawModelComparison('physicalComparison',Object.entries(item.metrics).map(([model,m])=>({model,...m})));
      }
      select.onchange=render;render();
    }catch(e){note.textContent='Không tải được kết quả đánh giá. '+e.message}
  }
  load();
})();
