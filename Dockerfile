FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOCOPS_DEPLOYMENT_MODE=local

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system appuser && useradd --system --gid appuser --create-home appuser

WORKDIR /app

COPY requirements-portable.txt .
RUN pip install --no-cache-dir -r requirements-portable.txt

COPY . .

RUN python manage.py collectstatic --noinput && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "python manage.py migrate --noinput && waitress-serve --host=0.0.0.0 --port=${PORT:-8000} --trusted-proxy=* --trusted-proxy-count=1 --trusted-proxy-headers='x-forwarded-proto x-forwarded-for' config.wsgi:application"]
