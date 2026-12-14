# Hệ thống nhà thông minh AI – Raspberry Pi 5 và ESP32-S3

[English](README.md) · [Xem video trên YouTube](https://www.youtube.com/watch?v=d6SU66fm2kI) · [Phần cứng và GPIO](hardware/README.md) · [KiCad](hardware/kicad/README.md) · [Kiểm thử](tests/README.md)

Hệ thống cho phép điều khiển thiết bị trong phòng bằng tiếng Việt. Raspberry Pi 5 xử lý yêu cầu và kiểm tra phản hồi. Hai bo ESP32-S3 đảm nhiệm thu phát âm thanh, đo cảm biến, chụp ảnh, hiển thị và điều khiển thiết bị.

<p align="center">
  <a href="https://www.youtube.com/watch?v=d6SU66fm2kI"><img src="images/prototype.jpg" width="640" alt="Mô hình thực tế với màn hình TFT và loa"></a><br>
  <a href="https://www.youtube.com/watch?v=d6SU66fm2kI"><b>▶ Xem video hoạt động</b></a>
</p>

## Phần việc của tôi

Tôi đề xuất ý tưởng, thiết kế phần cứng và lựa chọn mô-đun. Tôi tham gia xử lý thuật toán nhận diện âm thanh, xác định ngưỡng và trích xuất đặc trưng. Tôi cũng trực tiếp đo kiểm, khoanh vùng và xử lý lỗi trên testboard, PCB và phần mềm. Đây là sản phẩm của nhóm.

## Thiết kế phần cứng

Bo mạch tích hợp hai vị trí cho ESP32-S3, kết nối Ethernet W5500, âm thanh I²S và hai ngõ PWM cho đèn và quạt. Bản vẽ KiCad có 21 footprint và 229 đoạn đường đồng ở mặt dưới. Ảnh trên là mô hình đã lắp ráp. Phiên bản PCB bên trong chưa được đối chiếu trực tiếp với tệp thiết kế này.

| Sơ đồ nguyên lý | Đường đồng mặt dưới, nhìn từ trên |
| :---: | :---: |
| [![Sơ đồ nguyên lý](images/schematic-overview.png)](images/schematic-overview.png) | [![Đường mạch PCB](images/pcb-routing.png)](images/pcb-routing.png) |

[Mở tài liệu KiCad](hardware/kicad/README.md) · [Đối chiếu linh kiện](hardware/kicad/design-inventory.csv) · [Chân và tín hiệu](hardware/kicad/pad-map.csv)

Bộ tệp phục vụ đánh giá thiết kế. Cần kiểm tra lại chân UART, mã màn hình và các linh kiện chỉ xuất hiện trên sơ đồ trước khi sản xuất.

## Chức năng chính

- **Điều khiển bằng giọng nói hoặc thủ công.** Điều chỉnh độ sáng đèn, tốc độ quạt và gửi lệnh hồng ngoại cho máy lạnh Panasonic. Pi đối chiếu trạng thái mà vi điều khiển phản hồi.
- **Theo dõi môi trường.** Đọc nhiệt độ, độ ẩm từ DHT11 và tín hiệu hiện diện từ RD-04. Màn hình ST7789 dùng LVGL để hiển thị trạng thái.
- **Xử lý ảnh.** Gateway chụp từng ảnh JPEG theo yêu cầu. Khi có trọng số phù hợp, Pi tổng hợp kết quả phân loại biểu cảm từ nhiều khung hình.
- **Xử lý hội thoại.** Pi có thể xử lý trực tiếp lệnh đơn giản hoặc gọi Qwen qua Ollama khi cần ngữ cảnh. Edge TTS được ưu tiên khi khả dụng, Piper là phương án dự phòng. Một số dịch vụ cần Internet.

## Kiến trúc và mã nguồn

[![Sơ đồ hệ thống](docs/architecture/system.png)](https://www.youtube.com/watch?v=d6SU66fm2kI)

| Khối | Chức năng | Giao tiếp |
| --- | --- | --- |
| [ESP32-S3 cảm biến và chấp hành](firmware/ESP32_S3_Sensor_Stream/README.md) | Phát hiện tiếng nói, đọc cảm biến, hiển thị và điều khiển đầu ra | I²S, SPI, GPIO, PWM, IR, UART1 |
| [ESP32-S3 camera](firmware/ESP32_S3_cam/README.md) | Chụp ảnh, chuyển tiếp dữ liệu giữa UART và Ethernet W5500 | Bus camera, SCCB, SPI, TCP, HTTP |
| [Raspberry Pi 5](raspberry-pi/README.md) | Điều phối V1, nhận dạng tiếng nói, kiểm tra lệnh, xử lý ảnh, tổng hợp giọng nói và MQTT tùy chọn | TCP 5000, HTTP 8000, Ollama và MQTT |

Khi cần thay đổi độ sáng, Pi gửi mã yêu cầu cùng giá trị PWM 8 bit. Bo chấp hành áp dụng giá trị rồi trả trạng thái. Nếu giá trị trả về khác yêu cầu, Pi không báo thành công. ACK chỉ xác nhận trạng thái do vi điều khiển báo về. Muốn kết luận đèn sáng đúng mức, quạt quay đúng tốc độ hay máy lạnh đã nhận IR thì cần đo hoặc quan sát độc lập.

[Xem giao thức](docs/protocol.md) · [Bảng linh kiện và GPIO](hardware/README.md) · [Đối chiếu báo cáo với mã V1](docs/report/README.md)

## Xử lý âm thanh

ESP32-S3 chuyển dữ liệu I²S sang PCM16 đơn kênh, 16 kHz. Hai khối liên tiếp có đỉnh biên độ từ 600 trở lên sẽ kích hoạt thu. Bộ đệm vòng giữ tối đa 500 ms âm thanh trước khi kích hoạt. Pi tiếp tục kiểm tra cả đỉnh biên độ và RMS trước bước nhận dạng.

Mã có hai hướng trích xuất, gồm vector 163 đặc trưng và biểu diễn log-Mel kích thước 32 × 128. Tiny và Small có thể xử lý lệnh ngắn. Khi thỏa điều kiện từ đánh thức, Medium có thể xử lý lại chính đoạn âm thanh đó. [Tài liệu xử lý tín hiệu](docs/architecture/README.md) mô tả chi tiết từng ngưỡng và cách xử lý khi thiếu mô hình.

## Chạy kiểm thử

Tại thư mục gốc, dùng Python 3.12 và NumPy. Các bài kiểm thử chạy được khi chưa có bo mạch, dịch vụ mạng hay trọng số mô hình.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tests/requirements.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Khi triển khai, giữ nguyên từng thư mục sketch và dùng [lv_conf.h](firmware/config/lv_conf.h) cho LVGL 8.4. [Hướng dẫn Raspberry Pi](raspberry-pi/README.md) liệt kê mô hình, dịch vụ và cấu hình riêng cần bổ sung. Trên Linux, xem lệnh chạy trong [README tiếng Anh](README.md).

## Kết quả và giới hạn kiểm thử

**20 bài kiểm tra trên máy tính đã đạt** với Python 3.12.14 và NumPy 2.3.5. Các bài kiểm tra bao gồm logic Python, một số hằng số và quan hệ giữa các tệp firmware. Bản xuất thiếu trọng số đã huấn luyện, mã ứng dụng di động và nhật ký đo thực tế. Chưa biên dịch firmware hoặc kiểm chứng toàn hệ thống trên bo thật trong lần đóng gói này.

| Vấn đề | Cách xử lý trong mã |
| --- | --- |
| Mẫu âm thanh có thể chứa ký tự xuống dòng hoặc chuỗi giống lệnh | Đọc đủ số byte đã khai báo trước khi tìm dòng lệnh tiếp theo. |
| Lệnh gửi lại có thể kích hoạt thiết bị hai lần | Dùng cùng mã yêu cầu. Bo lưu tám mã đã hoàn thành và trả lại trạng thái khi gặp mã trùng. |
| Gói cảm biến lặp làm sai trung bình | Bỏ mẫu lỗi và mẫu có số thứ tự lặp khi tổng hợp dữ liệu theo cửa sổ 20 giây. |

Ưu tiên đo tiếp chất lượng UART ở 2 Mbaud, quan sát PWM ở nhiều mức và đánh giá nhận dạng dưới các mức ồn khác nhau. Xem [quy trình kiểm thử](tests/README.md) và [hình trích từ báo cáo](docs/report/README.md).

## Cấu trúc thư mục

| Thư mục | Nội dung |
| --- | --- |
| [raspberry-pi](raspberry-pi/) | 20 mô-đun Python, danh sách phụ thuộc và cấu hình MQTT mẫu |
| [firmware](firmware/) | Hai sketch độc lập, giao diện và cấu hình LVGL |
| [hardware](hardware/) | Dự án KiCad, linh kiện, phân bổ chân và điểm đo kiểm |
| [images](images/) | Ảnh mô hình và hình xem trước thiết kế |
| [docs](docs/) | Kiến trúc, giao thức và hình trích từ đề xuất ban đầu |
| [tests](tests/) | Kiểm thử trên máy tính và kế hoạch đo trên phần cứng |

## Tác giả

Sinh viên năm 4 ngành Kỹ thuật Máy tính, Trường Đại học Công nghiệp TP.HCM (IUH). Hồ sơ tập trung vào phần việc cá nhân về tích hợp phần cứng, xử lý tín hiệu và gỡ lỗi trong đồ án nhóm.
