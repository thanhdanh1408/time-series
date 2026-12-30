# Hồ sơ hướng phát triển tương lai

Đóng băng, EWMA và phương án gộp cảnh báo được người thực hiện chọn đưa ra ngoài phạm vi triển khai chính của đồ án ngày 17/11/2026.

- Dịch vụ thử nghiệm 8771 đã dừng, liên kết bị gỡ khỏi giao diện chính.
- Cách khởi động thông thường qua start_sht31_guards.ps1 và module lab.sht31_guards_service đều từ chối bật lại khi scope_status.json ghi deferred_to_future_work.
- Hai tệp kiểm thử mở rộng được lưu trong thư mục tests ở đây, không nằm trong tập kiểm thử mặc định của prototype chính.
- Mã thuật toán và công cụ phát triển còn lưu trong lab/sht31_guards.py, lab/sht31_guards_service.py và scripts/develop_sht31_guards.py để truy vết; không được gọi từ IF/LSTM hoặc bộ thu chính.
- Dữ liệu, protocol, khóa cấu hình và các số liệu lịch sử vẫn ở experiments/sht31_guards_dev_20261117; chúng bị loại khỏi kết quả chính.
- Không coi việc thử nghiệm tiếp phần này là điều kiện hoàn thành đồ án.
