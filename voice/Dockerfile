# Two images: "node" (speech and speech-to-text, on a GPU host) and "bridge" (HTTP, on the management server).

FROM python:3.12-slim AS bridge
WORKDIR /app
COPY requirements-bridge.txt .
RUN pip install --no-cache-dir -r requirements-bridge.txt
COPY bridge.py .
USER nobody
CMD ["python", "bridge.py"]

FROM python:3.12-slim AS node
WORKDIR /app
# cpu, cu126 (Tesla P4; later builds dropped Pascal) or cu129 (RTX 50xx; needs 12.8 or newer).
# 2.13.0 is the last torch built for both, and both bring the CUDA 12 libraries Whisper needs.
ARG TORCH_BUILD=cpu
RUN pip install --no-cache-dir torch==2.13.0 --index-url https://download.pytorch.org/whl/${TORCH_BUILD}
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Word lists for pronunciation. The third is only there so g2p-en doesn't try to download it.
ENV NLTK_DATA=/usr/local/share/nltk_data
RUN python - <<'PY'
import hashlib, os, urllib.request, zipfile
base = "https://raw.githubusercontent.com/nltk/nltk_data/550b6625bcef1f2abff2ff770a5a0d272c9c6b2a/packages/"
for name, digest in {
    "corpora/cmudict": "d07cca47fd72ad32ea9d8ad1219f85301eeaf4568f8b6b73747506a71fb5afd6",
    "taggers/averaged_perceptron_tagger_eng": "6025f530624335c67d6547d44757b357b4e79bae030a0383e9887a92c1718f0b",
    "taggers/averaged_perceptron_tagger": "e1f13cf2532daadfd6f3bc481a49859f0b8ea6432ccdcd83e6a49a5f19008de9",
}.items():
    data = urllib.request.urlopen(base + name + ".zip").read()
    assert hashlib.sha256(data).hexdigest() == digest, name
    path = os.path.join(os.environ["NLTK_DATA"], name + ".zip")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)
    zipfile.ZipFile(path).extractall(os.path.dirname(path))
PY
COPY server.py speech_text.py ./
# Models download here on first start; keep it on a volume.
ENV HF_HOME=/models
VOLUME /models
EXPOSE 10201 10301
CMD ["python", "server.py"]
