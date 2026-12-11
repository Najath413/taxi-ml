.PHONY: setup data check validate prepare train tune register serve lint test notebook

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements-dev.txt

data:
	.venv/bin/python src/download_data.py

check:
	.venv/bin/python src/check_data.py

validate:
	.venv/bin/python -m src.validate

prepare:
	.venv/bin/python -m src.prepare

train:
	.venv/bin/python -m src.train

tune:
	.venv/bin/python -m src.tune

register:
	.venv/bin/python -m src.register

# API on the laptop (port 8001; the Docker API uses 8000)
serve:
	.venv/bin/uvicorn serving.app:app --reload --port 8001

# The same two checks CI runs on every push (.github/workflows/ci.yml)
lint:
	.venv/bin/ruff check .

test:
	.venv/bin/python -m pytest -q

notebook:
	.venv/bin/jupyter lab
