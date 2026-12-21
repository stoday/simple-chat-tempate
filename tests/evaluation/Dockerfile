FROM python:3.11-slim
WORKDIR /runner
COPY tests/requirements.txt tests/
RUN pip install --no-cache-dir -r tests/requirements.txt
COPY docs/text_to_sql_qa_test_cases.md docs/
COPY tests/run_text_to_sql.py tests/
COPY tests/evaluation/evaluate.py tests/evaluation/cases.json tests/evaluation/
ENTRYPOINT ["python", "tests/evaluation/evaluate.py", "--output", "/results"]
