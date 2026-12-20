"""Set the API version of one environment: the newTag line in infra/k8s/overlays/<env>/kustomization.yaml.

Used by the Deploy workflow (.github/workflows/deploy.yml); Argo CD then rolls the change out.
Edits that one line only, so the file's comments stay (`kustomize edit set image` drops them).

    python infra/gitops/set_image.py local 3d3e1e4a9ee4c8a7aad721677951a0f14269b9a2
    prints:  <old tag> <new tag>      exit code 0 (also when it is already that version)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

OVERLAYS = Path(__file__).resolve().parent.parent / "k8s" / "overlays"
API_IMAGE = "ghcr.io/najath413/taxi-ml/api"  # the image name in infra/k8s/base/deployment.yaml
COMMIT = re.compile(r"^[0-9a-f]{40}$")


def set_tag(text: str, tag: str, image: str = API_IMAGE) -> tuple[str, str]:
    """Return (new text, old tag). Only the newTag of the entry `- name: <image>` changes."""
    if not COMMIT.match(tag):
        raise ValueError(f"not a full commit id: {tag!r} (images are tagged with the 40-character commit id)")
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip() == f"- name: {image}"), None)
    if start is None:
        raise ValueError(f"no image entry '- name: {image}'")
    indent = len(lines[start]) - len(lines[start].lstrip()) + 2  # the entry's own keys
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.strip() and (len(line) - len(line.lstrip())) < indent:
            break  # left the entry without finding newTag
        match = re.match(r"^(\s*newTag:\s*)(\S+)(.*)$", line.rstrip("\n"))
        if match:
            old = match.group(2)
            lines[i] = f"{match.group(1)}{tag}{match.group(3)}\n"
            return "".join(lines), old
    raise ValueError(f"the entry for {image} has no newTag")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("env", help="overlay name: local, aws, eks")
    parser.add_argument("tag", help="full commit id of the image to run")
    args = parser.parse_args()
    path = OVERLAYS / args.env / "kustomization.yaml"
    if not path.is_file():
        sys.exit(f"unknown environment {args.env!r}: no {path}")
    try:
        new, old = set_tag(path.read_text(encoding="utf-8"), args.tag)
    except ValueError as e:
        sys.exit(str(e))
    path.write_text(new, encoding="utf-8")
    print(old, args.tag)


if __name__ == "__main__":
    main()
