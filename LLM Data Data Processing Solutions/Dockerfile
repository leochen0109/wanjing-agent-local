# Backend + prebuilt UI. Build the UI first (cd frontend && npm run build) so web/ exists.
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "psycopg[binary]>=3.1"
COPY backend ./backend
COPY web ./web
ENV LDPS_DATA_DIR=/data
EXPOSE 8790
CMD ["sh", "-c", "python -m backend.seed && uvicorn backend.main:app --host 0.0.0.0 --port 8790"]
