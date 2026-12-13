FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

RUN pip install --no-cache-dir playwright==1.66.0 \
    && install -d -o pwuser -g pwuser /data
WORKDIR /app
COPY monitor.py .
USER pwuser
ENTRYPOINT ["python", "/app/monitor.py"]
