FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=5000

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py schema.sql seed.py ./
COPY templates ./templates
COPY static ./static

# Run as a normal user, not root. It owns /app so it can write giftswap.db and app.log.
RUN useradd --uid 10001 --no-create-home appuser && chown appuser /app
USER 10001

EXPOSE 5000
CMD ["sh", "-c", "export HOST=0.0.0.0; python seed.py && exec python app.py"]
