FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.source="https://github.com/Foxilein/LagWatch" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LAGWATCH_DB=/data/lagwatch.sqlite3

# Only the ping executable needs a capability when unprivileged ping sockets are disabled.
RUN apt-get update \
    && apt-get install -y --no-install-recommends iputils-ping libcap2-bin \
    && rm -rf /var/lib/apt/lists/* \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
    && setcap cap_net_raw=ep /usr/bin/ping \
    && groupadd --gid 10001 lagwatch \
    && useradd --uid 10001 --gid lagwatch --no-create-home lagwatch \
    && install -d -o lagwatch -g lagwatch /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY lagwatch/ lagwatch/
RUN chmod -R a+rX lagwatch

USER lagwatch
CMD ["python", "-m", "lagwatch"]
