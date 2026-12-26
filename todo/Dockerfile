FROM python:3.12-slim
WORKDIR /app
COPY server.py overview.py watch.py ./
USER nobody
EXPOSE 8771
CMD ["python", "server.py"]
