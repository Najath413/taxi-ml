.PHONY: setup data check notebook

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt

data:
	.venv/bin/python src/download_data.py

check:
	.venv/bin/python src/check_data.py

notebook:
	.venv/bin/jupyter lab
