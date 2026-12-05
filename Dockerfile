FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY frontend ./frontend
COPY fixtures ./fixtures
COPY data ./data
RUN useradd --uid 10001 --no-create-home app
USER app
# One worker: each borrower's WebSocket holds a Live session in this process.
# APP_MODULE switches the same image to Case Assist (backend.assist.server:app).
CMD exec uvicorn ${APP_MODULE:-backend.main:app} --host 0.0.0.0 --port ${PORT} --ws-ping-interval 20 --ws-ping-timeout 30 --proxy-headers --forwarded-allow-ips='*'
