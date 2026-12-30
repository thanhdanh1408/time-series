# Kết quả triển khai mã nguồn ngày 01/11/2026

## Phạm vi đã hoàn thành

Đã có bản ứng dụng chạy độc lập từ `source_code` cho giai đoạn giả lập PeMS04. Môi trường mới dùng Python 3.12.10, bộ thư viện cài cục bộ đã được sao chép độc lập và kiểm tra. Không dùng `.venv` bị lỗi của prototype cũ để chạy ứng dụng.

Dashboard tại **http://127.0.0.1:8765**, tài liệu API tại **http://127.0.0.1:8765/docs**. Experiment đang phục vụ là `baseline_replay`; model và chỉ số offline là baseline kế thừa, các phiên MQTT/database được tạo mới.

## Những thay đổi chính

| Thành phần | Nội dung |
|---|---|
| Mã ứng dụng | Có backend FastAPI, broker aMQTT, replay publisher, SQLite, IF/LSTM AE và Dashboard trong `source_code` |
| Môi trường | `.venv` mới có interpreter nền còn tồn tại; `requirements.lock.txt`, `setup.ps1`, lệnh `doctor` |
| Snapshot | `snapshots/baseline_20261018` có manifest SHA256, dữ liệu/model/báo cáo/mã cũ và backup SQLite |
| Experiment | Dữ liệu, cấu hình, model, báo cáo và runtime nằm riêng theo ID trong `experiments/` |
| Bảo toàn kết quả | Từ chối ghi đè ID, prepare/train lại trên cùng đợt; baseline replay không được train |
| Huấn luyện | Chỉ chọn cấu hình/ngưỡng trên validation; không tự xuất kết quả test |
| Khóa thực nghiệm | Hash dữ liệu, model, config và source trước evaluate; đợt tiếp theo lưu thêm bản source tại `provenance/source` |
| Đánh giá | Lệnh evaluate riêng, xuất predictions, P/R/F1, micro metrics và hình; từ chối ghi đè kết quả |
| LSTM score | Có `window_mse` và `last_point_mse`, dùng thống nhất offline/online; loss huấn luyện vẫn là MSE toàn cửa sổ |
| Vận hành | Start/stop/status theo experiment, chạy nền ẩn, kiểm tra tiến trình trước khi dừng |
| Truy vết giao diện | Hiển thị ID và phân biệt kết quả offline kế thừa với các phiên replay mới |

## Kết quả kiểm tra thực tế

- **22/22 kiểm tra pytest vượt qua**, không lỗi hoặc bỏ qua; có các kiểm tra cũ và kiểm tra mới về workspace, checksum, chống ghi đè, bảo toàn provenance và score.
- `pip check`: **No broken requirements found**.
- `doctor`: dùng đúng `source_code/.venv`; các thư viện được kiểm tra nạp từ môi trường mới.
- JavaScript `app.js` và `circuit.js`: kiểm tra cú pháp thành công.
- HTTP Dashboard, JS, Plotly cục bộ, trang 3D, catalog và bảng kết quả: trả HTTP 200.
- Launcher đã start, stop, đổi experiment và khởi động lại baseline thành công.

### Kiểm chứng MQTT/API/SQLite/inference

| Đợt | Số ca | Bản tin logic lưu | Kết quả | Sai khác score lớn nhất trong ca không mất mẫu |
|---|---:|---:|---|---:|
| baseline_replay, ba node | 5 | 2.695 | Tất cả đạt | 1,12 × 10⁻⁸ |
| software_smoke_20261101, một node, last_point_mse | 5 | 895 | Tất cả đạt | 8,94 × 10⁻⁸ |

Năm ca gồm dữ liệu nền, mixed, gửi trùng, bỏ mẫu và publisher reconnect. Nhãn online/offline khớp 100% trong các ca không mất mẫu; các ca payload không hợp lệ được từ chối. Ca thiếu mẫu kiểm tra reset/warmup, không áp đặt khớp với ngữ cảnh offline liên tục.

### Kiểm tra quy trình train/evaluate

Đã chạy một cấu hình nhỏ: một node, W=8, bốn cây IF, LSTM 4–2–2–4, một epoch, score điểm cuối. Sau `train` không có `test_metrics.csv` và đã có training lock. Sau lệnh `evaluate` riêng mới có bảng test, predictions và biểu đồ. Kết quả này chỉ chứng minh quy trình phần mềm hoạt động; không được dùng làm kết luận mô hình cải tiến đã hiệu quả hoặc đạt G1.

### Bảo toàn prototype gốc

Đã đối chiếu SHA256 của **157 tệp** mã, cấu hình, dữ liệu, model và báo cáo của prototype gốc với snapshot; không phát hiện thay đổi. Database snapshot được tạo bằng SQLite backup nhất quán; không so byte của bản backup với tệp gốc vì cách bố trí vật lý/WAL có thể khác. Không chạy backend hoặc train trên prototype gốc.

## Hiện vật

- [Hướng dẫn chạy và lệnh thực nghiệm](README.md).
- [Môi trường mới](environment_ready_2026-11-01.json).
- [Tổng hợp kiểm chứng dạng JSON](verification/implementation_verification.json).
- [JUnit của bộ kiểm tra](verification/unit_tests.xml).
- [Kiểm chứng MQTT baseline](experiments/baseline_replay/reports/live_verification.json).
- [Kiểm chứng MQTT score điểm cuối](experiments/software_smoke_20261101/reports/live_verification.json).
- [Snapshot manifest](snapshots/baseline_20261018/snapshot.json).

## Giới hạn và công việc tiếp theo

- Đây là nền tảng thực nghiệm giai đoạn giả lập. Chưa thực hiện nghiên cứu cải tiến chính thức, nhiều seed, node xác nhận giữ riêng hoặc chứng minh đạt tiêu chí G1.
- Chưa chạy ngâm hai giờ, thử broker/backend crash hoặc thực nghiệm ESP32–SHT31.
- Năm ca live ngắn xác nhận tính nhất quán pipeline, không chứng minh chất lượng phát hiện tốt. Chỉ số baseline cũ còn thấp và được giữ nguyên.
- Đã thử chụp Dashboard bằng Edge headless, nhưng tiến trình GPU của trình duyệt lỗi trong ngữ cảnh thực thi nên chưa có ảnh chụp/kiểm tra trực quan mới. Các endpoint HTTP và cú pháp JS đã kiểm tra; cần xem giao diện trực tiếp trong trình duyệt của người dùng.
- Môi trường hiện tại chạy được từ thư viện cục bộ sao chép độc lập. Chưa kiểm thử tải/cài toàn bộ lock từ Internet trên máy sạch.

Công việc tiếp theo là khóa protocol, dữ liệu giữ riêng và mục tiêu chất lượng; sau đó chạy ma trận cải tiến trên validation với các ID mới. Chưa chuyển sang phần cứng.
