FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests ./tests

RUN mkdir -p /app/data

ENV GOLDBOT_DATA_DIR=/app/data
ENV TRADING_MODE=PAPER_ONLY
ENV ALLOW_PRIVATE_ENDPOINTS=false
ENV ALLOW_ORDER_PLACEMENT=false
ENV ALLOW_LIVE_TRADING=false

EXPOSE 8000

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
