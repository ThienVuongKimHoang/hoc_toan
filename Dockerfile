FROM python:3.11-slim

WORKDIR /app

# Không cần gcc / libpq-dev: psycopg2-binary và các package còn lại
# đều cài từ wheel dựng sẵn (psycopg2-binary bundle sẵn libpq).

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Đổi công thức Word sang đối tượng MathType. Gói khai báo Python >=3.12 nhưng đã chạy thử
# đúng trên 3.11, nên bỏ qua kiểm tra phiên bản; ghim đúng bản đã đọc mã nguồn.
RUN pip install --no-cache-dir --no-deps --ignore-requires-python omml-converter==0.1.0

# Luyện phát âm (pron_engine.py): espeak-ng đổi chữ → âm vị chuẩn, onnxruntime chạy model nhận âm vị.
# Cố ý cài ở LỚP RIÊNG thay vì thêm vào requirements.txt: sửa requirements làm lớp pip ở trên cài lại
# toàn bộ (~2.4 GB) trong khi đĩa server còn rất ít. Model (~340 MB) không nằm trong image mà mount
# vào /app/models (xem docker-compose.yaml, scripts/build_pron_model.py). Chạy local: pip install
# onnxruntime==1.19.2 + cài espeak-ng (brew/apt).
RUN apt-get update && apt-get install -y --no-install-recommends espeak-ng && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir onnxruntime==1.19.2

COPY . .

EXPOSE 8000

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
