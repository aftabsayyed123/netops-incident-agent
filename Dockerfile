FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY netops ./netops
COPY runbooks ./runbooks
COPY eval_incidents.py ./
RUN useradd --create-home app
USER app
EXPOSE 8000
CMD ["uvicorn", "netops.api:app", "--host", "0.0.0.0", "--port", "8000"]
