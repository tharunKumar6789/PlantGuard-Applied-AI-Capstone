FROM python:3.13.14-slim
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
COPY requirements-lock.txt /tmp/
RUN python -m pip install --only-binary=:all: -r /tmp/requirements-lock.txt && python -m pip check
RUN useradd --create-home --uid 10002 tester
USER tester
WORKDIR /home/tester
