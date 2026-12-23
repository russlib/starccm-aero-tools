"""Create one immutable, source-bound mesh export package without remote access.

Only audited @@TOKEN@@ occurrences are substituted. Fir source bytes are checked
by generated runtime guards; this offline builder does not open the Fir source.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
TARGETS = ("mesh-x",)
SOURCE_KEYS = {"job_id", "path", "sha256", "bytes", "iteration", "cells", "type"}
TOKEN = re.compile(r"@@[A-Z_0-9]+@@")
# This list is intentionally explicit. Editing template identity sites requires
# reviewing this audit too; arbitrary text/number substitutions are forbidden.
TOKEN_COUNTS = {'ExportMeshGallerySweep.java': {'SOURCE_BYTES': 1,
                                 'SOURCE_CELLS': 1,
                                 'SOURCE_JOB': 5,
                                 'SOURCE_PATH': 1,
                                 'SOURCE_SHA256': 1,
                                 'TARGET': 1},
 'encode.sh': {'TARGET': 1},
 'encode_video.py': {'SOURCE_BYTES': 1,
                     'SOURCE_CELLS': 1,
                     'SOURCE_ITERATION': 1,
                     'SOURCE_JOB': 1,
                     'SOURCE_PATH': 1,
                     'SOURCE_SHA256': 1,
                     'SOURCE_TYPE': 1,
                     'TARGET': 2},
 'job.sh': {'SOURCE_JOB': 1, 'SOURCE_PATH': 1, 'SOURCE_SHA256': 1, 'TARGET': 1},
 'manifest.json': {'SOURCE_BYTES': 1,
                   'SOURCE_CELLS': 1,
                   'SOURCE_ITERATION': 1,
                   'SOURCE_JOB': 1,
                   'SOURCE_PATH': 1,
                   'SOURCE_SHA256': 1,
                   'SOURCE_TYPE': 1,
                   'TARGET': 1},
 'resource_usage.py': {},
 'run_render.py': {},
 'source_guard.py': {'SOURCE_BYTES': 1,
                     'SOURCE_CELLS': 1,
                     'SOURCE_ITERATION': 1,
                     'SOURCE_JOB': 1,
                     'SOURCE_PATH': 1,
                     'SOURCE_SHA256': 1},
 'validate_output.py': {'TARGET': 1}}


def validate_source(source: dict) -> dict:
    """Validate metadata only; canonical real-file proof is mandatory on Fir."""
    if type(source) is not dict or set(source) != SOURCE_KEYS:
        raise ValueError("source requires exactly job_id, path, sha256, bytes, iteration, cells, type")
    job = source["job_id"]
    if type(job) is not str or re.fullmatch(r"[1-9][0-9]{0,17}", job) is None:
        raise ValueError("job_id must be a positive numeric string of at most 18 digits")
    if type(source["sha256"]) is not str or re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is None:
        raise ValueError("sha256 must be exactly 64 lowercase hexadecimal characters")
    if type(source["bytes"]) is not int or not 1 <= source["bytes"] <= 1024**5:
        raise ValueError("bytes must be a positive bounded integer")
    if type(source["iteration"]) is not int or source["iteration"] != 0:
        raise ValueError("mesh iteration must be exactly 0")
    # Any mesh size: the generated runtime checks the real cell count natively before and after rendering.
    if type(source["cells"]) is not int or not 1 <= source["cells"] <= 10**12:
        raise ValueError("cells must be a positive bounded integer")
    if type(source["type"]) is not str or source["type"] not in ("meshed", "shared-coarse-input"):
        raise ValueError("source type must be meshed or shared-coarse-input")
    raw = source["path"]
    if type(raw) is not str or len(raw) > 1024 or re.fullmatch(r"/scratch/[A-Za-z0-9_./-]+", raw) is None:
        raise ValueError("path must be an absolute Fir /scratch result path with safe characters")
    path = PurePosixPath(raw)
    if (path.as_posix() != raw or any(part in (".", "..") for part in raw.split("/"))):
        raise ValueError("path must be canonical")
    if source["type"] == "meshed":
        if len(path.parts) < 6 or path.parts[-3:] != ("results", job, "meshed.sim"):
            raise ValueError("meshed path must end /results/<job_id>/meshed.sim")
    elif (job != "65070578" or raw != "/scratch/cfdreader/aero/full-car-fresh-benchmark-20261014-1730/input.sim"
            or source["cells"] != 40976103):
        raise ValueError("shared-coarse-input is restricted to the pinned 65070578 coarse input")
    return dict(source)


def _runtime(source: dict, target: str) -> dict[str, bytes]:
    values = {"SOURCE_JOB": source["job_id"], "SOURCE_PATH": source["path"],
              "SOURCE_SHA256": source["sha256"], "SOURCE_BYTES": str(source["bytes"]),
              "SOURCE_ITERATION": str(source["iteration"]), "SOURCE_CELLS": str(source["cells"]),
              "TARGET": target, "SOURCE_TYPE": source["type"]}
    output = {}
    for name, counts in TOKEN_COUNTS.items():
        raw = (TEMPLATES / name).read_bytes()
        if b"\r" in raw:
            raise ValueError(f"Template must use LF: {name}")
        template = raw.decode("utf-8")
        actual = {token[2:-2]: template.count(token) for token in set(TOKEN.findall(template))}
        if actual != counts:
            raise ValueError(f"Audited token sites differ in {name}: {actual}")
        rendered = TOKEN.sub(lambda match: values[match.group()[2:-2]], template)
        if "@@" in rendered:
            raise ValueError(f"Residual template token in {name}")
        output[name] = rendered.encode("utf-8")
    manifest = json.loads(output["manifest.json"])
    expected = {"job": source["job_id"], **{key: source[key] for key in SOURCE_KEYS - {"job_id"}}}
    if manifest["expected_source"] != expected or manifest["targets"] != [target]:
        raise ValueError("Rendered manifest identity does not match requested source/target")
    return output


def prepare(source: dict, target: str, destination: Path) -> dict:
    """Create-only package; return the exact persisted export plan.

    An existing destination (including an incomplete package) always raises.
    Partial packages remain available for inspection and have no valid plan.
    """
    source = validate_source(source)
    if type(target) is not str or target not in TARGETS:
        raise ValueError("Unsupported mesh target")
    if not isinstance(destination, Path):
        raise TypeError("destination must be a pathlib.Path")
    runtime = _runtime(source, target)
    files = [{"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
             for name, data in sorted(runtime.items())]
    plan = {
        "schema": 1, "kind": "mesh", "target": target, "source": source, "files": files,
        "gallery_view_ids": ["front-wing", "rear-wing", "undertray", "bodywork", "suspension", "chassis-tubes", "driver", "full-car-context"],
        "output_prefixes": {"preview": "preview-", "render": "render-"},
        "encoder": {"script": "encode.sh", "render_directory_env": "AERO_ENCODE_RENDER_DIR",
                    "variants": [target + "-4k.mp4", target + "-1080p.mp4"],
                    "frames": 450, "fps": 30, "preview_encodable": False, "separate_allocation": True},
    }
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in runtime.items():
        with (destination / name).open("xb") as stream:
            stream.write(data)
    with (destination / "export-plan.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(plan, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return plan
