FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BAKUFU_DB=/data/bakufu.sqlite3
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && install -d -m 0700 -o 10001 -g 10001 /data
COPY bakufu/ ./bakufu/
USER 10001:10001
CMD ["python", "-m", "bakufu"]
