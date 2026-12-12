"""Flag newer CPython patch tags in the version series carried by the SBOM."""
import json
from pathlib import Path
import re
import subprocess


def latest_patch(tags, series):
    pattern = re.compile(r"v" + re.escape(series) + r"\.([0-9]+)")
    return max((int(match[1]) for tag in tags if (match := pattern.fullmatch(tag))), default=None)


def main():
    inventory = json.loads(Path("legal/SBOM.cdx.json").read_bytes())
    version = next(c["version"] for c in inventory["components"] if c["bom-ref"] == "cpython")
    series, patch = version.rsplit(".", 1)
    response = subprocess.check_output([
        "/usr/bin/curl", "--fail", "--silent", "--show-error", "--max-time", "20",
        "--max-filesize", "262144", "--header", "Accept: application/vnd.github+json",
        "--user-agent", "Mountora-runtime-review",
        "https://api.github.com/repos/python/cpython/tags?per_page=100",
    ])
    tags = [item["name"] for item in json.loads(response)]
    latest = latest_patch(tags, series)
    if latest is None:
        raise SystemExit(f"Review upstream support for CPython {series}")
    if latest > int(patch):
        raise SystemExit(f"CPython {series}.{latest} is available. Review upstream fixes and the bundled runtime.")
    print(f"CPython {version} is current among returned patch tags for {series}")


if __name__ == "__main__":
    main()
