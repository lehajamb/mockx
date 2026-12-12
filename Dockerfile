FROM python:3.11-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends build-essential curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /opt/mockx

COPY requirements.txt pyproject.toml ./
RUN CXXFLAGS="-std=gnu++14 -Wno-deprecated-declarations" pip install --no-cache-dir -r requirements.txt

COPY ./src ./src
COPY ./templates ./templates
COPY ./configs ./configs

RUN mkdir -p /opt/mockx/logs /opt/mockx/store && \
    useradd -ms /bin/bash trader && \
    chown -R trader:trader /opt/mockx

USER trader

ENV CFG_PATH=/etc/mockx/mockx.yml \
    FIX_CONFIG_FILE=/etc/mockx/fix.cfg \
    PYTHONPATH=/opt/mockx/src \
    PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "-m", "mockx.cli"]
