.PHONY: setup data check validate prepare train tune register test notebook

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

test:
	.venv/bin/python -m pytest -q

notebook:
	.venv/bin/jupyter lab
