FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py talk_calendar.py .

ENV MCP_PORT=8000
EXPOSE 8000
USER nobody
CMD ["python", "server.py"]
