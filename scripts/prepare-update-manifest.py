"""Create metadata from an approved official draft response and exact local ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import re

REPOSITORY = "pramitm1910-droid/Mountora"
ASSET = "Mountora-Beta-Installer.zip"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    parser.add_argument("installer", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", type=int, required=True)
    args = parser.parse_args()
    draft = json.loads(args.draft.read_bytes())
    tag = draft["tag_name"]
    root = "https://api.github.com/repos/" + REPOSITORY + "/releases/"
    release_id = draft["id"]
    if (type(release_id) is not int or release_id <= 0 or draft.get("url") != root + str(release_id)
            or draft.get("draft") is not True or draft.get("prerelease") is not True
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-beta\.[1-9][0-9]*", tag)
            or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", args.version)
            or not 0 < args.build <= 999999999):
        raise ValueError("Expected an official draft beta with a canonical version")
    assets = [asset for asset in draft["assets"] if asset["name"] == ASSET]
    if len(assets) != 1 or args.installer.name != ASSET:
        raise ValueError("Expected one branded installer")
    asset = assets[0]
    if type(asset["id"]) is not int or asset["id"] <= 0 or asset.get("url") != root + "assets/" + str(asset["id"]):
        raise ValueError("Unexpected installer asset identity")
    with args.installer.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
        length = archive.tell()
    if not 0 < length <= 128 * 1024 * 1024 or (asset["size"], asset.get("digest")) != (length, "sha256:" + digest):
        raise ValueError("Official asset bytes differ from the local installer")
    manifest = dict(schema=1, repository=REPOSITORY, releaseID=release_id, tag=tag, channel="beta",
                    version=args.version, build=str(args.build), architecture="arm64", minimumMacOSMajor=26,
                    assetID=asset["id"], asset=ASSET, size=length, sha256=digest)
    with args.output.open("x") as output:
        json.dump(manifest, output, indent=2, sort_keys=True)
        output.write("\n")


if __name__ == "__main__":
    main()
