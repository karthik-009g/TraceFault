FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/tracefault/bin:$PATH
WORKDIR /app
COPY requirements.lock /app/requirements.lock
RUN python -m venv /opt/tracefault && pip install --no-deps --only-binary=:all: -r requirements.lock
COPY pyproject.toml README.md /app/
COPY src/tracefault /app/src/tracefault
RUN pip wheel --no-deps --no-build-isolation . -w /tmp/wheels && pip install --no-deps /tmp/wheels/tracefault-*.whl && pip check && rm -rf /tmp/wheels /app/src && mkdir -p /var/lib/tracefault && chown 65534:65534 /var/lib/tracefault && chmod 0700 /var/lib/tracefault
USER 65534:65534
EXPOSE 8000
CMD ["python","-m","tracefault.runtime","api"]
