# Kết quả kiểm tra môi trường trước triển khai mã nguồn

> Hồ sơ lịch sử của bước kiểm tra ban đầu. Sau bước này, mã nguồn và `.venv` riêng đã được triển khai trong `source_code`. Trạng thái mới nằm tại [kết quả triển khai](KET_QUA_TRIEN_KHAI_2026-11-01.md); không dùng kết luận “chưa sẵn sàng” bên dưới để mô tả môi trường hiện tại.

Ngày kiểm tra: 01/11/2026, múi giờ UTC+07. Kết quả chi tiết: [environment_check_2026-11-01.json](environment_check_2026-11-01.json).

## 1. Kết luận

Đã tạo `D:\DoAnTotNghiep\source_code`. Máy có Python 3.12 x64 chạy được và các kiểm tra thư viện/model/MQTT đều thành công trong chế độ chẩn đoán. Tuy nhiên, môi trường chạy baseline hiện tại **chưa sẵn sàng để dùng theo quy trình thông thường**: `.venv` cũ không khởi chạy được vì đường dẫn Python nền đã mất; Python hệ thống chưa cài bộ phụ thuộc của dự án.

Chưa viết thêm mã nguồn ứng dụng, chưa di chuyển prototype, chưa cài/gỡ thư viện và chưa huấn luyện model mới. Không chạy backend baseline để tránh cập nhật database/trạng thái phiên trong lúc kiểm tra.

## 2. Máy tính và công cụ

| Thành phần | Kết quả |
|---|---|
| Windows | Windows 10, build 19045, nền tảng 64 bit |
| CPU | Intel Core i7-1185G7 @ 3.00 GHz, 8 bộ xử lý logic |
| RAM hệ thống báo | 23,39 GiB; RAM khả dụng khoảng 12,5 GiB ở lần đo đầu |
| Dung lượng trống ổ C | Khoảng 202,16 GiB tại thời điểm đo |
| Dung lượng trống ổ D | Khoảng 183,38 GiB tại thời điểm đo |
| Python hệ thống | 3.12.10, 64 bit; phù hợp ràng buộc `>=3.12,<3.13` của dự án |
| Đường dẫn Python | `C:\Users\DELL\AppData\Local\Programs\Python\Python312\python.exe` |
| pip | 25.0.1, gọi được bằng `python -m pip` |
| Git | Tìm được executable trên PATH |
| Node/npm | Tìm được trên PATH; chưa cần cho backend Python và Dashboard tĩnh hiện có |
| uv | Không tìm được trên PATH hoặc tại đường dẫn người dùng mặc định đã kiểm tra |
| Mosquitto | Không tìm được trên PATH; prototype hiện dùng aMQTT, không phải điều kiện bắt buộc |
| Thiết bị TensorFlow nhận diện trong phép thử | CPU; chưa thực hiện benchmark hoặc huấn luyện đầy đủ |

Các số RAM/dung lượng trống thay đổi theo thời điểm. Cấu hình này cho phép tiếp tục chuẩn bị thực nghiệm CPU quy mô nhỏ; thời gian huấn luyện thực tế cần đo sau khi có môi trường chính thức.

Truy vấn phần cứng qua CIM/WMI bị giới hạn trong ngữ cảnh thực thi, nên thông tin được đọc lại qua Python, Windows registry và Windows memory API. Đây không phải bằng chứng hệ điều hành của người dùng bị lỗi.

## 3. Nguyên nhân lỗi `.venv` cũ

Tệp `iot_outlier_lab/.venv/pyvenv.cfg` đang ghi:

```text
home = C:\Users\DELL\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none
```

Đường dẫn này và `python.exe` trong đó không tồn tại ở thời điểm kiểm tra. Gọi trực tiếp `iot_outlier_lab/.venv/Scripts/python.exe --version` trả mã lỗi 1:

```text
error: uv trampoline failed to spawn Python child process
Caused by: entity not found (os error 2)
```

Như vậy, launcher Python của `.venv` không tìm được interpreter nền đã cấu hình. Kết quả này khác với lỗi quyền sandbox đã xử lý trước đây: công cụ chạy lệnh hiện đã hoạt động.

Không sửa `pyvenv.cfg` của baseline, không thay executable và không cài lại trên baseline trong đợt kiểm tra này.

## 4. Phụ thuộc phần mềm

Đối chiếu 14 phụ thuộc trực tiếp trong `iot_outlier_lab/pyproject.toml` với metadata dưới `.venv/Lib/site-packages`:

| Thư viện | Phiên bản yêu cầu | Metadata môi trường cũ |
|---|---|---|
| TensorFlow | 2.20.0 | Khớp |
| scikit-learn | 1.8.0 | Khớp |
| pandas | 2.3.3 | Khớp |
| NumPy | 2.5.4 | Khớp |
| Matplotlib | 3.11.2 | Khớp |
| FastAPI | 0.143.3 | Khớp |
| Uvicorn | 0.54.0 | Khớp |
| paho-mqtt | 2.1.0 | Khớp |
| aMQTT | 0.12.1 | Khớp |
| requests | 2.34.2 | Khớp |
| httpx | 0.28.1 | Khớp |
| Plotly | 7.1.0 | Khớp |
| psutil | 7.2.2 | Khớp |
| pytest | 9.1.1 | Khớp |

Python hệ thống không có metadata của cả 14 phụ thuộc này. Việc các gói còn nằm trong `.venv` không làm cho lệnh `python -m lab.api` bằng Python hệ thống tự chạy được.

Kiểm tra metadata của 87 distribution và 124 yêu cầu phụ thuộc đang áp dụng trên Python/Windows hiện tại không phát hiện gói thiếu hoặc lệch ràng buộc phiên bản. Kiểm tra này không bao gồm các optional extra không được kích hoạt và không thay thế kiểm thử chạy thực.

## 5. Những kiểm tra đã thực sự chạy

Để phân biệt lỗi launcher với lỗi thư viện, các tiến trình Python chẩn đoán sử dụng Python hệ thống và tạm thêm `iot_outlier_lab/.venv/Lib/site-packages` vào `sys.path`. Không thay đổi PATH hệ thống hoặc cấu hình môi trường cũ. Tắt ghi bytecode; các dữ liệu tạm được ghi trong thư mục tạm.

| Kiểm tra | Kết quả | Giới hạn |
|---|---|---|
| NumPy | Import, tạo mảng và tính trung bình thành công | Không phải benchmark |
| pandas | Import, tạo DataFrame và tính trung bình thành công | Không thay dữ liệu gốc |
| scikit-learn | Fit Isolation Forest rất nhỏ trên dữ liệu chẩn đoán trong bộ nhớ và tính score thành công | Không train lại model của đồ án |
| TensorFlow | Import và nhân ma trận thành công, nhận diện CPU | Không kiểm tra huấn luyện đầy đủ hoặc GPU |
| FastAPI/Uvicorn | Import; endpoint chẩn đoán trong bộ nhớ trả HTTP 200 bằng TestClient | Không khởi động API của baseline |
| MQTT | Broker aMQTT tạm và Paho client publish/subscribe thành công, MQTT 3.1.1, QoS 1 | Broker chỉ bind localhost ở cổng tạm; không dùng backend/DB baseline |
| Matplotlib | Vẽ và xuất PNG vào bộ nhớ thành công | Không ghi đè hình báo cáo |
| requests/httpx/Plotly/psutil/pytest/joblib | Import thành công | Chưa chạy kiểm thử ứng dụng hoặc tải tài nguyên từ Internet |
| Kết nối localhost | Tạo socket lắng nghe, gửi và nhận dữ liệu trong tiến trình thành công | Chưa kiểm tra kết nối từ ESP32/mạng LAN |

Hai cảnh báo không làm phép thử thất bại:

- FastAPI/Starlette TestClient phát cảnh báo deprecation liên quan httpx. Ghi nhận để xử lý khi chuẩn bị môi trường mới; chưa tự nâng phiên bản thư viện.
- Trong lần tải model, Matplotlib không ghi được cache mặc định của tài khoản từ ngữ cảnh sandbox và tự chuyển sang thư mục tạm. Khi chuẩn bị môi trường mới, nên cấu hình `MPLCONFIGDIR` về đường dẫn có quyền ghi trong dự án hoặc thư mục tạm. TensorFlow cũng có cảnh báo deprecation API nội bộ, nhưng suy luận vẫn thành công.

## 6. Dữ liệu, model và cổng dịch vụ

### Dữ liệu PeMS04

- Đọc được `data/raw/PEMS04.npz`.
- Kích thước: 32.956.284 byte.
- Header mảng: `(16992, 307, 3)`, kiểu `<f8`.
- SHA256 tính lại:

```text
95a3c9b720fffdb85f0330d09bfab41b0b3cad0ca86c0d7d5f3accacb4ac999a
```

- Mã kiểm tra khớp `data/manifest.json`. Đây là kiểm tra toàn vẹn, chưa phải đánh giá lại chất lượng dữ liệu/nhãn.

### Model baseline

Cả ba thư mục `pems04_node_000`, `pems04_node_001`, `pems04_node_002` có metadata, scaler, Isolation Forest và LSTM Autoencoder. Kiểm tra ZIP của các model Keras không phát hiện mục lỗi.

Đã tải thực tế scaler/IF/LSTM của cả ba node và suy luận trên cửa sổ cuối của train tương ứng. Tất cả trả score hữu hạn và đầu ra LSTM đúng kích thước cửa sổ đã lưu. Phiên bản được đọc là `pems04-20261018T064231`. Không lưu lại hiện vật hoặc dự đoán vào baseline.

### Cổng dịch vụ

- Không thấy listener cho TCP 8765 và 18883 trong kết quả `netstat` tại thời điểm đo.
- Bind thử `127.0.0.1:8765` và `127.0.0.1:18883` thành công rồi đóng ngay.
- Backend/broker baseline không được khởi động trong đợt kiểm tra này. Không thể suy từ FastAPI/MQTT chẩn đoán thành toàn bộ ứng dụng đã chạy lại thành công.

## 7. Việc phải làm trước khi viết mã nguồn ứng dụng

1. Bảo toàn baseline và bộ kết quả hiện có trước khi thay đổi môi trường hoặc sao chép mã nguồn.
2. Tạo môi trường mới tại `source_code/.venv` bằng Python 3.12.10 đang tồn tại, tránh phụ thuộc đường dẫn Python nền đã mất.
3. Dựng bộ phụ thuộc có khóa phiên bản và ghi lại cách tái lập. Không chỉ dựa vào cách tạm thêm `site-packages` trong kiểm tra chẩn đoán.
4. Kiểm tra import, phụ thuộc và model bằng chính Python của môi trường mới.
5. Chuẩn bị bản mã làm việc và database thử nghiệm riêng trong `source_code`; sau đó mới chạy kiểm thử baseline/API/replay mà không ghi đè hiện vật cũ.
6. Chỉ sau khi môi trường mới đạt mới triển khai các thay đổi mô hình và hệ thống theo kế hoạch Chương 3.

Các bước cài đặt/khôi phục trên chưa được thực hiện ở đợt này; yêu cầu hiện tại là tạo thư mục và kiểm tra môi trường trước khi viết mã.
