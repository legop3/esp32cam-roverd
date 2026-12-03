FROM node:22-alpine AS webtools
WORKDIR /build
RUN npm install --no-audit --no-fund esp-web-tools@10 esbuild@0.25.0
RUN ./node_modules/.bin/esbuild node_modules/esp-web-tools/dist/web/install-button.js --bundle --format=esm --target=es2022 --outfile=/out/install-button.js
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg openssl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge.py ui.html .
COPY --from=webtools /out/ /app/assets/
COPY firmware /firmware
ARG FIRMWARE_VERSION=bundled
ENV FIRMWARE_VERSION=$FIRMWARE_VERSION
ENV PYTHONUNBUFFERED=1
EXPOSE 8080 8443
VOLUME /data
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=2)"
CMD ["python","bridge.py"]
