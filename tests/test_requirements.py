"""A package that appears in several requirements files must have the SAME version in all of them.

Why: the model is trained with requirements.txt (laptop, Airflow) and served with
requirements-serving.txt (API image). If someone upgrades scikit-learn in one file and forgets the
other, the model is trained with one version and served with another: no error, maybe different
predictions. This test turns that silent risk into a red test.
"""

import itertools
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = ["requirements.txt", "requirements-serving.txt", "requirements-dev.txt"]

# Different package names that install the SAME code (see requirements-serving.txt)
SAME_CODE = {"xgboost-cpu": "xgboost", "mlflow-skinny": "mlflow"}

# "name[extras] <op> version" at the start of a line, e.g. "dvc[s3]==3.67.1  # comment"
PACKAGE_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)(\[[^\]]*\])?\s*(==|>=|<=|~=|!=|>|<)\s*([^\s#;]+)")


def read_pins(path: Path) -> dict[str, str]:
    """{package: version} for every exact (==) pin in one file. Names normalized: 'PyYAML' -> 'pyyaml'."""
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = PACKAGE_LINE.match(line)
        if match and match.group(3) == "==":
            name = match.group(1).lower().replace("_", "-")
            pins[SAME_CODE.get(name, name)] = match.group(4)
    return pins


def mismatches(a: dict[str, str], b: dict[str, str]) -> list[str]:
    """Packages pinned in both, with different versions."""
    return [f"{name}: {a[name]} vs {b[name]}" for name in sorted(a.keys() & b.keys()) if a[name] != b[name]]


@pytest.mark.parametrize("first, second", list(itertools.combinations(FILES, 2)))
def test_shared_packages_have_the_same_version(first, second):
    problems = mismatches(read_pins(ROOT / first), read_pins(ROOT / second))
    assert not problems, f"{first} and {second} disagree: {problems}. Use the same version in both."


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-serving.txt"])
def test_training_and_serving_files_pin_exact_versions(name):
    """'>=' would let pip pick a newer version at build time: the image would change without us knowing."""
    loose = [
        line.strip()
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
        if PACKAGE_LINE.match(line) and PACKAGE_LINE.match(line).group(3) != "=="
    ]
    assert not loose, f"{name} has packages without an exact '==' version: {loose}"


def test_mlflow_server_matches_the_client():
    """The MLflow server image (docker/mlflow/Dockerfile) and the client library must be the same version."""
    dockerfile = (ROOT / "docker" / "mlflow" / "Dockerfile").read_text(encoding="utf-8")
    server = re.search(r"mlflow/mlflow:v([0-9.]+)", dockerfile).group(1)
    assert server == read_pins(ROOT / "requirements.txt")["mlflow"]


def test_the_check_catches_a_drift(tmp_path):
    """The test above is only useful if it can fail: feed it two files that disagree."""
    training = tmp_path / "training.txt"
    serving = tmp_path / "serving.txt"
    training.write_text("scikit-learn==1.9.1\nxgboost==3.4.1\nPyYAML==6.0.4\n")
    serving.write_text("scikit-learn==1.10.0  # someone upgraded only here\nxgboost-cpu==3.4.1\npyyaml==6.0.4\n")

    # xgboost vs xgboost-cpu and PyYAML vs pyyaml count as the same package; only sklearn differs
    assert mismatches(read_pins(training), read_pins(serving)) == ["scikit-learn: 1.9.1 vs 1.10.0"]
