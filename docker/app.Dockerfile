FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /opt/rift
# The app needs A's storage driver and the UI libraries; inference is pure Python.
COPY requirements.txt requirements-app.txt /tmp/
RUN pip install -r /tmp/requirements.txt -r /tmp/requirements-app.txt
# Source, configs, assets and models are bind-mounted by compose.yaml, so the app
# always sees the bundle the pipeline last published.
EXPOSE 8501
CMD ["streamlit", "run", "app/streamlit_app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
