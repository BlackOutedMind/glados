FROM python:3.12-slim
WORKDIR /app
COPY *.py ./
# A new named volume takes over the owner of this folder.
RUN mkdir /data && chown nobody /data
ENV DATA_DIR=/data
VOLUME /data
USER nobody
EXPOSE 8771
CMD ["python", "server.py"]
