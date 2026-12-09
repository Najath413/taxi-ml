# Airflow + a SEPARATE Python environment for our ML code.
#
#   Airflow's Python  (/home/airflow/.local)  schedules tasks, runs the web UI
#   /opt/ml-venv                              runs OUR scripts: python -m src.validate, src.tune, ...
#
# Two environments because Airflow and MLflow each need many libraries, sometimes in different
# versions; installing both into one environment can break one of them.
# (In Phase 5 on Kubernetes, each task gets its own container instead: same idea, stronger walls.)
FROM apache/airflow:3.4.0-python3.12

USER root
RUN python -m venv /opt/ml-venv && chown -R airflow: /opt/ml-venv
USER airflow

COPY requirements.txt /tmp/requirements.txt
RUN /opt/ml-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

# libgit2 (used by DVC to read the Git repository) refuses folders owned by another user.
# The project folder is mounted from Windows, so it doesn't belong to the "airflow" user: allow it.
RUN printf '[safe]\n\tdirectory = *\n' > /home/airflow/.gitconfig
