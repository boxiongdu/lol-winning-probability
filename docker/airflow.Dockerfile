ARG AIRFLOW_VERSION=3.1.8
FROM apache/airflow:${AIRFLOW_VERSION}-python3.11
ARG AIRFLOW_VERSION

# A's ingestion + B's pinned training stack. Pin Airflow so these never change it.
COPY requirements.txt requirements-modeling.txt requirements-champion.txt /tmp/
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" \
    -r /tmp/requirements.txt -r /tmp/requirements-champion.txt
