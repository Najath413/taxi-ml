# The official MLflow image + boto3, the library MLflow needs to read/write S3 storage.
# Keep the version equal to mlflow in requirements.txt.
FROM ghcr.io/mlflow/mlflow:v3.18.0
RUN pip install --no-cache-dir boto3==1.44.21
