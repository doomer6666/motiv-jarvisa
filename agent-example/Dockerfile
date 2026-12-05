FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py stand_auth.py eval_classifier.py eval_cases.jsonl eval_extraction.py extraction_cases.jsonl ./
COPY src/ ./src/
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
