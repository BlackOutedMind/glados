# Built from the repository root, for persona/. See compose.yaml.
FROM python:3.12-slim
WORKDIR /app
COPY orchestrator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY orchestrator/server.py orchestrator/speech.py orchestrator/persona.py orchestrator/toolcalls.py ./
COPY orchestrator/web web
COPY persona persona
USER nobody
CMD ["python", "server.py"]
