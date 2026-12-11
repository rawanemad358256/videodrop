FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=7860 \
    DOWNLOAD_DIR=/tmp/videodrop-files \
    PYTHONUNBUFFERED=1

EXPOSE 7860

CMD ["sh", "-c", "gunicorn -w 1 -k gthread --threads 8 --timeout 900 -b 0.0.0.0:${PORT} app:app"]
