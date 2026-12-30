# IoT Outlier Lab — mã nguồn thực nghiệm Chương 3

Ứng dụng cục bộ dùng PeMS04 để thực nghiệm Isolation Forest và LSTM Autoencoder, phát lại dữ liệu qua MQTT thật, lưu SQLite và theo dõi trên Dashboard tiếng Việt.

Mã làm việc và môi trường độc lập nằm trong `source_code`. Prototype ban đầu ở `../iot_outlier_lab` được giữ làm nguồn đối chiếu. ESP32–SHT31 đã có kiểm tra đọc thật qua USB/I2C và kiểm tra ngắn luồng Wi-Fi → MQTT → SQLite → dashboard ngày 09/11/2026. Chưa xác nhận chạy dài, phục hồi sau sự cố hoặc chất lượng mô hình cảm biến.

## Thu dữ liệu ESP32–SHT31 qua Wi-Fi/MQTT

[Hướng dẫn từng bước](../output/HUONG_DAN_ESP32_SHT31_WIFI_MQTT.md). Cách cắm thực tế đang hoạt động là **GPIO22=SDA, GPIO21=SCL**. Firmware ở `firmware/ESP32_SHT31_MQTT`; điền Wi-Fi trong `arduino_secrets.h` trên máy trước khi nạp. Đã thêm thư viện ArduinoMqttClient.

```powershell
.\.venv\Scripts\python.exe -m lab.cli start --experiment baseline_replay
```

Toàn bộ giao diện dùng **http://127.0.0.1:8765**: `/` là thực nghiệm giả lập, `/hardware/` là số đo ESP32–SHT31 và `/hardware/model/` là IF/LSTM của dữ liệu thiết bị thật. Không cần mở cổng HTTP 8766 hoặc 8770. MQTT của ESP32 vẫn dùng TCP **18884**; SQLite riêng tại `experiments/sht31_live/sht31.sqlite3`. Bộ nhận không dùng mô hình PeMS04, lưu °C/%RH, trạng thái cảm biến, boot/sequence, chất lượng thời gian và chống trùng. Trang thu thật không tạo số đo giả khi chưa có ESP32 gửi dữ liệu. Firewall và IP broker xem trong hướng dẫn.

Kiểm tra thực ngày 09/11/2026 đã thao tác dashboard và xuất CSV 182 mẫu, đối chiếu khớp với API/SQLite tại mốc chốt. Các mẫu đã lưu là seq 5–186 liên tục; seq 1–4 chưa có trong database. [Báo cáo và bằng chứng](../output/kiem_tra_ESP32_SHT31/kiem_tra_MQTT_20261109_205946/KET_QUA_KIEM_TRA_MQTT.md). Đây là kết quả thu nhận ngắn, không phải đánh giá mô hình hoặc biên bản đạt G1.

## Chạy ngay trên máy hiện tại

Mở PowerShell tại `D:\DoAnTotNghiep\source_code`:

```powershell
.\.venv\Scripts\python.exe -m lab.cli start --experiment baseline_replay
```

Mở **http://127.0.0.1:8765**. Tài liệu API: **http://127.0.0.1:8765/docs**.

Hoặc chạy `start.ps1`. Chạy `stop.ps1` để dừng đúng server thuộc dự án. Launcher chạy nền với cửa sổ ẩn, kiểm tra PID, thời điểm khởi động và câu lệnh trước khi dừng tiến trình. Log nằm trong `experiments/<id>/runtime/`.

```powershell
.\.venv\Scripts\python.exe -m lab.cli status --experiment baseline_replay
.\.venv\Scripts\python.exe -m lab.cli stop --experiment baseline_replay
```

Dashboard cho phép chọn node, kịch bản, lỗi truyền nhận, số nhịp, tốc độ phát; xem flow, score/ngưỡng, cảnh báo, phiên, đối chiếu offline/online và xuất CSV. Phần đầu giao diện xác định đợt thực nghiệm và nguồn kết quả kế thừa.

## Môi trường

- Python 3.12.10 x64 tại `.venv`; có interpreter nền hợp lệ trên máy.
- Các thư viện đã được sao chép thành bản độc lập từ bộ cài cục bộ đã kiểm tra, không tham chiếu `site-packages` của môi trường cũ qua `PYTHONPATH` hoặc `.pth`.
- `requirements.lock.txt` ghi đầy đủ phiên bản các distribution trong môi trường mới. `pyproject.toml` ghi các phụ thuộc trực tiếp; `uv.lock` kế thừa để tham khảo.
- Dựng lại trên máy khác có Python 3.12 và truy cập kho gói bằng `setup.ps1`, hoặc:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m lab.cli doctor
```

Lần triển khai này đã xác minh các thư viện nạp từ `.venv` mới và `pip check` thành công. Dựng lại từ Internet trên máy sạch chưa được kiểm thử. Nếu Python nền của máy bị gỡ, tạo lại môi trường từ Python 3.12 đang có.

## Bảo toàn baseline và quản lý đợt thực nghiệm

```text
source_code/
  lab/                         mã Python
  static/                      Dashboard và minh họa 3D
  scripts/verify_live.py        kiểm chứng MQTT/API/DB/inference
  tests/                       kiểm tra dữ liệu, schema, buffer, workspace, score
  snapshots/baseline_20261018/   bản sao baseline với manifest SHA256
  experiments/
    baseline_replay/            dữ liệu/model offline kế thừa, database live riêng
    software_smoke_20261101/    cấu hình nhỏ chỉ kiểm chứng phần mềm
  .venv/                       môi trường độc lập
```

Snapshot gồm mã, cấu hình, dữ liệu, model, báo cáo và bản backup SQLite nhất quán, không gồm `.venv` cũ. Kiểm tra SHA256 trước khi tạo experiment từ snapshot. Không thay quyền ACL để làm snapshot bất biến; chương trình dùng quy tắc không ghi đè và kiểm tra toàn vẹn.

`baseline_replay` không được prepare/train lại. Model và chỉ số offline là kết quả kế thừa ngày 18/10, không phải kết quả cải tiến mới. Database của experiment bắt đầu trống; các phiên kiểm thử mới được lưu riêng. Báo cáo live cũ được đổi tên thành `live_verification.inherited.json`.

Lệnh tạo snapshot và bản replay, chỉ dùng khi chưa tồn tại:

```powershell
.\.venv\Scripts\python.exe -m lab.cli snapshot
.\.venv\Scripts\python.exe -m lab.cli init --experiment baseline_replay
.\.venv\Scripts\python.exe -m lab.cli list
```

Các lệnh từ chối ghi đè ID cũ. Mọi đường dẫn ghi dữ liệu của ứng dụng được chọn theo experiment trong `source_code/experiments`, không trỏ lại thư mục prototype gốc.

## Một đợt phát triển mới

Ví dụ sau tạo đợt khám phá riêng. Chưa tự động thực hiện các lệnh này cho nghiên cứu chính thức:

```powershell
.\.venv\Scripts\python.exe -m lab.cli create --experiment dev_lastpoint_01 --score last_point_mse --seed 42 --epochs 12
.\.venv\Scripts\python.exe -m lab.cli prepare --experiment dev_lastpoint_01
.\.venv\Scripts\python.exe -m lab.cli train --experiment dev_lastpoint_01
# Kiểm tra bảng validation và training_lock.json trước khi chạy evaluate.
.\.venv\Scripts\python.exe -m lab.cli evaluate --experiment dev_lastpoint_01
```

Quy trình:

1. `create` chỉ sao chép raw data và cấu hình, không mang theo model hay kết quả test cũ.
2. `prepare` chia theo thời gian, fit thống kê injection từ train, tạo dữ liệu/nhãn riêng. Không được chuẩn bị lại trên cùng ID.
3. `train` chỉ huấn luyện và chọn cấu hình/ngưỡng bằng validation; chưa tạo `test_metrics.csv`. Sau huấn luyện, lưu hash dữ liệu, model, cấu hình và mã nguồn vào `training_lock.json`; đợt mới còn lưu bản mã tại `provenance/source`.
4. `evaluate` kiểm tra lock trước khi chấm test, xuất dự đoán, P/R/F1 theo node/kịch bản, micro metrics và biểu đồ. Từ chối chấm lại để ghi đè kết quả.
5. Nếu cấu hình/model/data/source đã đổi sau khóa, tạo experiment mới. Không sửa ngưỡng theo kết quả test.

Hai cách tính score LSTM: `window_mse` (baseline) và `last_point_mse`. Training loss/early stopping vẫn theo MSE toàn cửa sổ; score phát hiện được chọn riêng và lưu trong metadata, dùng thống nhất offline/online. Hai mô hình nhận đầy đủ chuỗi, suy luận độc lập.

Mỗi experiment của CLI dùng một seed. Ngày 09/11 đã chạy ma trận ba seed huấn luyện/bốn seed injection bằng `scripts/pems_controlled_study.py`, và mở rộng các node 3–5 bằng `scripts/confirm_pems_nodes.py`. Đây vẫn là dữ liệu PeMS04 cùng bộ/ngày, chưa phải bộ dữ liệu vật lý độc lập. Các test node 0–2 đã được xem nên kết quả cải tiến trên chúng là **khám phá**. G1 chưa được tự xác nhận từ các ca phần mềm.

Muốn chạy experiment khác ở các cổng mặc định, dừng server hiện tại trước:

```powershell
.\.venv\Scripts\python.exe -m lab.cli stop --experiment baseline_replay
.\.venv\Scripts\python.exe -m lab.cli start --experiment dev_lastpoint_01
```

## Kiểm chứng

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m lab.cli verify --experiment baseline_replay
```

`verify` yêu cầu server của đúng experiment đang chạy và không có replay khác. Thực hiện năm ca: nền, mixed, trùng, thiếu và publisher reconnect; sau đó thử ba payload không hợp lệ. Báo cáo nằm tại `experiments/<id>/reports/live_verification.json`.

Lệnh không ghi đè báo cáo verify đã tồn tại. Để kiểm chứng lại baseline, tạo ID replay khác bằng `init --experiment replay_check_02`, dừng server cũ rồi chạy server và verify theo ID mới.

Các ca không mất mẫu yêu cầu nhãn online/offline khớp 100%, sai khác score <1e-5. Ca thiếu mẫu kiểm tra reset/warmup; không áp đặt parity với chuỗi offline liên tục. `ingestion_errors` tăng ba trong bài verify do ba payload lỗi có chủ đích, không phải ba lỗi xử lý telemetry hợp lệ.

Các lần verify này là phiên ngắn, chưa thay thế ca hai giờ, broker/backend crash hoặc thiết bị thật. Kết quả tốt về pipeline không đồng nghĩa F1 mô hình đã đạt yêu cầu.

## Tài liệu

- [Kế hoạch Chương 3](../KE_HOACH_CHUONG_3_2026-10-31.md).
- [Chẩn đoán môi trường ban đầu](KIEM_TRA_MOI_TRUONG_2026-11-01.md) — hồ sơ lịch sử trước khi tạo `.venv` mới.
- [Môi trường hiện tại đã xác minh](environment_ready_2026-11-01.json).
- [Kết quả triển khai và kiểm chứng](KET_QUA_TRIEN_KHAI_2026-11-01.md).

Chỉ số trên PeMS04 phản ánh phát hiện lỗi chèn; dữ liệu nền chưa được chuyên gia xác nhận hoàn toàn bình thường. Model giao thông không dùng trực tiếp cho SHT31. Trang 3D chỉ minh họa hình học và điều khiển replay, không chứng minh có phần cứng hoặc firmware chạy thật.

## Thực nghiệm bổ sung 09/11/2026

- Dữ liệu thật: `start_sht31.ps1`, dashboard http://127.0.0.1:8766, broker LAN 18884.
- Mô hình nhiệt độ thử nghiệm: `start_sht31_model.ps1`, dashboard http://127.0.0.1:8770. Worker đọc số đo gốc, ghi `experiments/sht31_model_20261109/inference.sqlite3`; giữ riêng vai trò train/validation và dữ liệu tương lai.
- Hai mô hình SHT31 dùng scaler riêng, W16, IF100 và LSTM8/4, ngưỡng quantile99 validation nền. Chưa có nhãn hỏng cảm biến. Pha đưa tay có nhật ký là một tác động môi trường được người vận hành khai báo.
- Source/artifact, ablation và seed: `experiments/pems_controlled_20261109`; mở rộng node: `experiments/confirmation_nodes_003_005_20261109`.
- Tiền xử lý chu kỳ theo giờ/ngày từ train: `experiments/pems_seasonal_20261109`. F1 LSTM điểm cuối trung bình 41,26% trên PeMS04, còn là khám phá trên test đã xem.
- Kiểm tra phương pháp trên nguồn PeMS08 riêng (kho tác giả ASTGNN), khai báo trước khi xem test: `experiments/confirmation_pems08_20261109` và `confirmation_pems08_calendar_20261109`. Huấn luyện lại bằng train/validation PeMS08; raw/residual LSTM mixed F1 trung bình 27,15%/48,42%, không phải chuyển nguyên model hay nhãn sự cố thực tế.
- Hồ sơ hoàn thiện, Word/PDF và trạng thái kiểm thử: `../output/hoan_thien_chuong_3_20261109`.
- Ca thu tương lai 7.200 giây: `../output/kiem_tra_ESP32_SHT31/soak_20261109_2120/status.json`. Chỉ đánh dấu đạt khi `result.json` được tạo và từng điều kiện đều đạt; file trạng thái đang chạy không chứng minh ca hoàn tất.
- Firmware chẩn đoán v1.2 bổ sung lệnh UART cục bộ `TEST_WIFI_OFF_15000`, `TEST_REBOOT`, `TEST_CLOCK <nonce>`, giữ SDA22/SCL21. Ca dài dùng v1; chỉ nạp bản chẩn đoán sau khi chốt ca dài. Lệnh clock hỗ trợ so sánh đồng hồ qua round-trip UART, với giả định clock ổn định; không hiệu chuẩn đáp ứng nhiệt vật lý. Phiên bản đã nạp/thử được ghi trong hồ sơ phục hồi, không suy từ việc đã biên dịch. Chưa có hàng đợi ngoại tuyến nên phục hồi kết nối không đồng nghĩa không mất mẫu.

Không chạy lại các script tạo thí nghiệm trên cùng ID; chúng từ chối ghi đè để bảo toàn hiện vật. Các script kiểm thử tải/phục hồi phần mềm dùng database tạm được đánh dấu fixture, không phát dữ liệu giả vào luồng vật lý.


## Phạm vi chốt ngày 17/11/2026

Prototype chính tiếp tục dùng bộ thu ESP32–SHT31 và IF/LSTM ở cổng 8766/8770. Quy tắc đóng băng, EWMA và hybrid được chuyển sang hướng phát triển tương lai, không thuộc kết quả hoặc demo chính. Dịch vụ 8771 đã dừng, gỡ liên kết và chặn khởi động thông thường. Các kết quả lịch sử lưu riêng ở `experiments/sht31_guards_dev_20261117`; test mở rộng lưu ở `future_work/sht31_guards/tests`, ngoài tập test mặc định. Xem `../output/PHAM_VI_CHOT_2026-11-17.md`.

## Kiểm tra biểu đồ giả lập và đủ 5 dạng lỗi

Biểu đồ lưu lượng hiện từ mẫu đầu; điểm IF/LSTM bắt đầu sau khi có đủ 48 mẫu liên tiếp. Với `baseline_replay`, 360 nhịp mặc định chưa chứa dịch mức, trôi dần hoặc đứng yên trên node 000 (bắt đầu ở nhịp 645). Hỗn hợp trên node này cần đi tới nhịp 2120 mới xuất hiện đủ 5 dạng. Chọn 3399 nhịp nếu muốn phát toàn bộ tập test.

Publisher giới hạn lượng công việc chờ suy luận; `interval` là khoảng chờ tối thiểu, không đảm bảo tốc độ thực tế khi mô hình xử lý chậm. Giới hạn này tránh hàng đợi tăng liên tục và quá hạn PUBACK ở MQTT.

Script dưới đây thao tác dashboard bằng Chrome headless, chạy 6 kịch bản qua MQTT thật trên 3 node, kiểm tra biểu đồ, nhãn tham chiếu và parity offline/online. Cần cài thêm gói kiểm thử tùy chọn `playwright` (`python -m pip install playwright`); dùng Chrome đã cài trên Windows. Mặc định script đọc truth để chọn số nhịp đủ bao phủ mọi dạng lỗi trên mọi node, không phát toàn bộ test. Kết quả và ảnh nằm trong `verification/simulation_<thời gian>/`.

```powershell
.\.venv\Scripts\python.exe scripts/verify_simulation_dashboard.py
# Hoặc kiểm tra toàn bộ 3399 mẫu/node/kịch bản:
.\.venv\Scripts\python.exe scripts/verify_simulation_dashboard.py --ticks 3399
```

Kiểm tra pipeline đạt không có nghĩa mô hình phát hiện đúng mọi mẫu lỗi. Xem TP/FN và precision/recall trong `results.json`; giữ nguyên model và ngưỡng đã khóa.
