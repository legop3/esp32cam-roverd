FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge.py ui.html .
COPY firmware /firmware
ARG FIRMWARE_VERSION=bundled
ENV FIRMWARE_VERSION=$FIRMWARE_VERSION
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
VOLUME /data
CMD ["python","bridge.py"]
