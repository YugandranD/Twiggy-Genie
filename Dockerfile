FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m twiggy && mkdir /state && chown twiggy /state
COPY app app
COPY data data
COPY web web
ENV TWIGGY_DB=/state/twiggy.db PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER twiggy
EXPOSE 8000
CMD ["sh","-c","exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
