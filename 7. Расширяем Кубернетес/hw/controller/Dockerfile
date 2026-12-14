FROM python:3.12.16-slim

RUN pip install --no-cache-dir kubernetes==32.0.1 \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY controller.py /app/controller.py

ENV PYTHONDONTWRITEBYTECODE=1
USER 10001
CMD ["python", "-u", "/app/controller.py"]
