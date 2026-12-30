FROM python:3.13-slim
# ffmpeg and Opus for calls, the narrow font for !brat.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libopus0 fonts-liberation-sans-narrow \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py persona.md ./
CMD ["python", "bot.py"]
