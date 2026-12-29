FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -m -r -g appuser appuser
WORKDIR /home/appuser/app

COPY requirements.txt /home/appuser/requirements.txt
RUN pip install --no-cache-dir -r /home/appuser/requirements.txt

COPY --chown=appuser:appuser . /home/appuser/app

USER appuser

EXPOSE 5000
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "app:create_app()"]