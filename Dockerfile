FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .

RUN pip install -r requirements.txt

COPY . .

ENV DATABASE_PATH=/app/data/database.db
# Decides what "today" is. Override in docker compose if the household moves.
ENV TZ=America/New_York

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "app:app"]