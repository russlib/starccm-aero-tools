"""Local-only encoder for the guarded completed mesh X-plane sweep.

No STAR, scheduler, networking, publication, deletion, or source rewriting occurs.
MP4s use an explicit full-range RGB to limited-range BT.709 display conversion.
The PNG colour profile is unverified; MP4s are display renditions, not colourimetric
masters. Original PNG bytes are preserved.
Run: python encode_video.py --render-dir PATH [--output-parent PATH]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from uuid import uuid4
from validate_output import bounded_bytes, saved_representation_verified, saved_plane_regions_verified, validate_gallery, output_gallery, sweep_domain

SOURCE = {
    "job": "@@SOURCE_JOB@@", "path": "@@SOURCE_PATH@@", "type": "@@SOURCE_TYPE@@", "iteration": @@SOURCE_ITERATION@@, "initialized": False, "cells": @@SOURCE_CELLS@@,
    "bytes": @@SOURCE_BYTES@@,
    "sha256": "@@SOURCE_SHA256@@",
}
FRAME_COUNT, FPS, WIDTH, HEIGHT = 450, 30, 3840, 2160


@dataclass(frozen=True)
class Tools:
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    threads: int = 2


@dataclass(frozen=True)
class VideoSpec:
    width: int
    height: int
    frames: int
    fps: int
    crf: int


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(args: list[str]) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(f"{Path(args[0]).name} failed ({result.returncode}): {result.stderr[-4000:]}")
    # With -v error, decoder diagnostics on stderr are failures even if the tool exits 0.
    if result.stderr.strip():
        raise RuntimeError(f"{Path(args[0]).name} reported errors: {result.stderr[-4000:]}")
    return result


def _json(path: Path):
    return json.loads(bounded_bytes(path, 256 * 1024).decode("utf-8-sig"))


def _require(value: bool, message: str):
    if not value:
        raise ValueError(message)


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_contract(render: Path) -> dict:
    _require(not (render / "preview-complete").exists(), "Preview output cannot be encoded as a full mesh export")
    config_hash = hashlib.sha256(bounded_bytes(render / "render-config.json", 128 * 1024)).hexdigest()
    _require(bounded_bytes(render / "render-config.sha256", 100).decode().strip() == config_hash, "Render configuration hash mismatch")
    config = _json(render / "render-config.json")
    required = {"source_job": SOURCE["job"], "source_sha256": SOURCE["sha256"], "source_bytes": SOURCE["bytes"],
                "source_path": SOURCE["path"], "sweep_id": "@@TARGET@@",
                "iteration": SOURCE["iteration"], "initialized": False, "cells": SOURCE["cells"]}
    for key, value in required.items():
        _require(config.get(key) == value, f"Unexpected mesh source {key}")
    sweep = config["sweep"]
    for key, value in {"width": WIDTH, "height": HEIGHT, "frames": FRAME_COUNT, "fps": FPS,
                       "screen_up": "+Z", "screen_right": "+Y", "projection": "parallel", "mirrored": False,
                       "idealizations": False, "body_visible": False,
                       "direction": "upper-X to lower-X"}.items():
        _require(sweep.get(key) == value, f"Unexpected mesh sweep {key}")
    _require(not any(key in values for values in (config, sweep) for key in ("field", "field_class", "quantity", "units", "range")),
             "Mesh contract cannot contain a flow scalar field/quantity")
    _require(_finite(sweep.get("x_start_m")) and _finite(sweep.get("x_end_m")) and
             1 < sweep["x_start_m"] - sweep["x_end_m"] < 16, "Invalid upper-to-lower mesh extent")
    saved = _json(render / "saved-plane-metadata.json")
    _require(sha256_file(render / "saved-plane-metadata.json") == config.get("saved_plane_metadata_sha256") and
             saved.get("source_sha256") == SOURCE["sha256"], "Saved mesh plane metadata identity mismatch")
    plane = saved["plane"]
    _require(saved_plane_regions_verified(plane), "Unverified saved region volume input")
    _require(saved_representation_verified(saved) and
             plane.get("coordinate_system", {}).get("class") == "star.common.LabCoordinateSystem", "Unverified saved mesh representation/frame")
    normal = plane["normal_or_orientation"]["si_value"]
    _require(isinstance(normal, list) and len(normal) == 3 and all(_finite(x) for x in normal) and
             abs(normal[0]) >= .999 and abs(normal[1]) <= 1e-8 and abs(normal[2]) <= 1e-8, "Unverified saved X plane normal")
    contract = config.get("gallery_contract", 1)
    _require(type(contract) is int and contract in (1, 2), "Unknown gallery contract")
    # Legacy receipts predate gallery_contract/gallery metadata in the encoder.
    gallery = output_gallery(render, config) if contract == 2 else []
    gallery_count = len(validate_gallery(gallery, contract)) if contract == 2 else 7
    # Half-domain wording exactly as before, or a full domain whose evidence and centred framing pass validate_output's checks.
    domain = sweep_domain(sweep, config.get("gallery", []) if contract == 2 else [])
    _require(sweep.get("data_domain") == domain, "Unexpected mesh sweep data_domain")
    marker = f"{gallery_count} gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {config_hash}"
    _require(bounded_bytes(render / "render-complete", 1024).decode().strip() == marker, "Missing/mismatched completed mesh render marker")
    job = _json(render / "job-complete")
    for key, value in {"mode": "render", "source_job": SOURCE["job"], "source_path": SOURCE["path"], "iteration": SOURCE["iteration"], "cells": SOURCE["cells"], "sweep_id": "@@TARGET@@", "source_sha256": SOURCE["sha256"], "source_bytes": SOURCE["bytes"], "render_config_sha256": config_hash}.items():
        _require(job.get(key) == value, f"Post-render source verification failed: {key}")
    _require(hashlib.sha256(bounded_bytes(render / "executed-package.sha256", 128 * 1024)).hexdigest() ==
             config.get("runtime_package_sha256") == job.get("runtime_package_sha256"),
             "Frozen runtime package identity mismatch")
    macro = config.get("macro_sha256")
    _require(isinstance(macro, str) and len(macro) == 64 and all(c in "0123456789abcdef" for c in macro) and
             job.get("executed_macro_sha256") == macro, "Executed macro identity mismatch")
    for before, after in (("source.before.json", "source.after.json"), ("staged-copy.json", "staged-copy.after.json")):
        left, right = _json(render / before), _json(render / after)
        _require(left == right and left.get("source_sha256") == SOURCE["sha256"] and left.get("source_bytes") == SOURCE["bytes"] and left.get("source_job") == SOURCE["job"] and left.get("source_path") == SOURCE["path"] and left.get("cells") == SOURCE["cells"] and left.get("iteration") == SOURCE["iteration"], "Changed/unverified source or private copy receipt")
    validation = _json(render / "artifact-validation.json")
    _require(job.get("artifact_validation_sha256") == sha256_file(render / "artifact-validation.json") and
             validation.get("mode") == "render" and validation.get("source_sha256") == SOURCE["sha256"] and
             validation.get("render_config_sha256") == config_hash and len(validation.get("frames", [])) == FRAME_COUNT,
             "Completed image validation receipt mismatch")
    if contract == 2:
        _require(validation.get('gallery_failures', []) == [view for view in gallery if view.get('status') == 'failed'],
                 'Gallery failure validation receipt mismatch')
    rows = list(csv.DictReader(io.StringIO(bounded_bytes(render / "frame-metadata.csv", 128 * 1024).decode("utf-8-sig"))))
    _require(len(rows) == FRAME_COUNT, "Expected exactly 450 mesh coordinate rows")
    for index, row in enumerate(rows):
        coordinate = sweep["x_start_m"] + (sweep["x_end_m"]-sweep["x_start_m"])*index/(FRAME_COUNT-1)
        _require(row.get("frame") == str(index) and row.get("job") == SOURCE["job"] and row.get("iteration") == "0" and
                 row.get("initialized") == "false" and row.get("representation") == "Volume Mesh" and
                 row.get("domain") == domain, f"Wrong mesh frame provenance at index {index}")
        value = float(row["x_m"])
        _require(math.isfinite(value) and abs(value-coordinate) <= 1e-8, f"Wrong mesh coordinate at index {index}")
    return {"config": config, "config_sha256": config_hash, "coordinates": rows, "artifact_validation": validation}

def _validate_frames(frames: Path, spec: VideoSpec, tools: Tools) -> list[dict]:
    expected = [f"frame-{index:04d}.png" for index in range(spec.frames)]
    _require(sorted(path.name for path in frames.glob("*.png")) == expected, "Missing, extra, or non-contiguous PNG frames")
    records = []
    for name in expected:
        path = frames / name
        with path.open("rb") as stream:
            header = stream.read(24)
        _require(len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR",
                 f"Invalid PNG header: {name}")
        _require(struct.unpack(">II", header[16:24]) == (spec.width, spec.height), f"Wrong PNG dimensions: {name}")
        records.append({"name": name, "size_bytes": path.stat().st_size, "sha256": sha256_file(path)})
    sequence = str(frames / "frame-%04d.png")
    _run([tools.ffmpeg, "-hide_banner", "-v", "error", "-xerror", "-err_detect", "explode",
          "-threads", str(tools.threads), "-filter_threads", "1", "-filter_complex_threads", "1",
          "-framerate", str(spec.fps), "-start_number", "0", "-i", sequence,
          "-map", "0:v:0", "-an", "-f", "null", "-"])
    probe = json.loads(_run([tools.ffprobe, "-v", "error", "-threads", str(tools.threads), "-framerate", str(spec.fps),
                            "-start_number", "0", "-count_frames", "-show_streams", "-of", "json", sequence]).stdout)
    streams = probe["streams"]
    _require(len(streams) == 1 and int(streams[0]["nb_read_frames"]) == spec.frames, "PNG full-decode frame count mismatch")
    return records


def _inspect_video(path: Path, spec: VideoSpec, tools: Tools) -> dict:
    data = json.loads(_run([tools.ffprobe, "-v", "error", "-threads", str(tools.threads), "-count_frames", "-show_streams", "-show_format",
                            "-of", "json", str(path)]).stdout)
    _require(len(data["streams"]) == 1, "Encoded output must contain exactly one video stream")
    stream = data["streams"][0]
    _require(stream.get("codec_type") == "video" and stream.get("codec_name") == "h264" and
             stream.get("pix_fmt") == "yuv420p", "Encoded codec/pixel format mismatch")
    _require(stream.get("color_space") == "bt709" and stream.get("color_primaries") == "bt709" and
             stream.get("color_transfer") == "bt709" and stream.get("color_range") == "tv",
             "Encoded colour metadata mismatch")
    _require((stream["width"], stream["height"]) == (spec.width, spec.height), "Encoded dimensions mismatch")
    _require(Fraction(stream["avg_frame_rate"]) == spec.fps and Fraction(stream["r_frame_rate"]) == spec.fps,
             "Encoded frame rate mismatch")
    _require(int(stream["nb_read_frames"]) == spec.frames, "Encoded frame count mismatch")
    _require(abs(float(data["format"]["duration"]) - spec.frames / spec.fps) <= 0.001,
             "Encoded duration mismatch")
    _run([tools.ffmpeg, "-hide_banner", "-v", "error", "-xerror", "-err_detect", "explode",
          "-threads", str(tools.threads), "-filter_threads", "1", "-filter_complex_threads", "1",
          "-i", str(path), "-map", "0:v:0", "-an", "-f", "null", "-"])
    # Confirm faststart physically moved the MP4 metadata ahead of media bytes.
    atoms = []
    with path.open("rb") as binary:
        while binary.tell() < path.stat().st_size:
            offset = binary.tell()
            header = binary.read(8)
            _require(len(header) == 8, "Truncated MP4 atom")
            size, kind = struct.unpack(">I4s", header)
            if size == 1:
                extended = binary.read(8)
                _require(len(extended) == 8, "Truncated extended MP4 atom")
                size = struct.unpack(">Q", extended)[0]
                minimum = 16
            else:
                minimum = 8
            if size == 0:
                size = path.stat().st_size - offset
            _require(size >= minimum and offset + size <= path.stat().st_size, "Invalid MP4 atom size")
            atoms.append(kind)
            binary.seek(offset + size)
    _require(b"moov" in atoms and b"mdat" in atoms and atoms.index(b"moov") < atoms.index(b"mdat"),
             "MP4 is not faststart")
    return data


def _encode_variant(frames: Path, output: Path, spec: VideoSpec, tools: Tools) -> dict:
    _require(not output.exists(), "Refusing to overwrite output")
    _run([tools.ffmpeg, "-hide_banner", "-v", "error", "-n", "-xerror", "-err_detect", "explode",
          "-threads", str(tools.threads), "-filter_threads", "1", "-filter_complex_threads", "1",
          "-framerate", str(spec.fps), "-start_number", "0", "-i", str(frames / "frame-%04d.png"),
          "-map", "0:v:0", "-frames:v", str(spec.frames), "-an",
          "-vf", (f"scale={spec.width}:{spec.height}:flags=lanczos:out_color_matrix=bt709:in_range=full:out_range=tv,"
                    "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"),
          "-c:v", "libx264",
          "-threads", str(tools.threads),
          "-preset", "slow", "-crf", str(spec.crf), "-pix_fmt", "yuv420p",
          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
          "-r", str(spec.fps), "-fps_mode", "cfr", "-movflags", "+faststart", str(output)])
    probe = _inspect_video(output, spec, tools)
    return {"filename": output.name, "width": spec.width, "height": spec.height,
            "frame_count": spec.frames, "fps": spec.fps, "duration_seconds": spec.frames / spec.fps,
            "codec": "h264", "pixel_format": "yuv420p", "crf": spec.crf, "preset": "slow",
            "colour": {"matrix": "bt709", "primaries": "bt709", "transfer_tag": "bt709", "range": "tv",
                       "conversion": "RGB PNG assumed full range; explicit BT.709 output matrix; limited-range YUV",
                       "source_png_profile": "unverified; display rendition, not a colourimetric master"},
            "faststart": True, "threads": tools.threads, "size_bytes": output.stat().st_size,
            "sha256": sha256_file(output), "ffprobe": probe}


def encode(render_dir: Path, output_parent: Path | None = None, tools: Tools = Tools(), package: Path | None = None) -> Path:
    render = render_dir.resolve(strict=True)
    package = (package or Path(__file__).parent).resolve(strict=True)
    for executable in (tools.ffmpeg, tools.ffprobe):
        _require(shutil.which(executable) is not None, f"Missing executable: {executable}")
    contract = _validate_contract(render)
    metadata_names = ["render-config.json", "render-config.sha256", "render-complete", "job-complete",
                      "saved-plane-metadata.json", "artifact-validation.json", "source.before.json", "source.after.json",
                      "staged-copy.json", "staged-copy.after.json", "frame-metadata.csv", "executed-package.sha256"]
    if (render / 'gallery-failures.json').exists():
        metadata_names.append('gallery-failures.json')
    source_metadata = {name: sha256_file(render / name) for name in metadata_names}
    encoder_files = ["encode_video.py", "encode.sh", "validate_output.py", "source_guard.py", "manifest.json"]
    encoder_metadata = {name: hashlib.sha256(bounded_bytes(package / name, 256 * 1024)).hexdigest() for name in encoder_files}
    master_spec = VideoSpec(WIDTH, HEIGHT, FRAME_COUNT, FPS, 16)
    for frame in (render / "frames").iterdir():
        _require(frame.is_file() and not frame.is_symlink() and frame.stat().st_size <= 64 * 1024**2, "Missing, linked or oversized mesh PNG")
    records = _validate_frames(render / "frames", master_spec, tools)
    expected_frames = contract["artifact_validation"]["frames"]
    _require(len(records) == FRAME_COUNT, "Expected exactly 450 fully decoded mesh PNGs")
    for index, (record, expected) in enumerate(zip(records, expected_frames)):
        _require(expected.get("frame") == index and expected.get("sha256") == record["sha256"] and
                 expected.get("size_bytes") == record["size_bytes"], "PNG differs from completed render validation")
    parent = (output_parent or render).resolve(strict=True)
    _require(parent.is_dir(), "Output parent must be an existing directory")
    output = parent / ("encoded-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12])
    output.mkdir(exist_ok=False)
    try:
        variants = [
            _encode_variant(render / "frames", output / "mesh-x-4k.mp4", master_spec, tools),
            _encode_variant(render / "frames", output / "mesh-x-1080p.mp4", VideoSpec(1920, 1080, FRAME_COUNT, FPS, 18), tools),
        ]
        for record in records:
            _require(sha256_file(render / "frames" / record["name"]) == record["sha256"], "PNG input changed during encoding")
        for name, digest in source_metadata.items():
            _require(sha256_file(render / name) == digest, "Render metadata changed during encoding")
        for name, digest in encoder_metadata.items():
            _require(sha256_file(package / name) == digest, "Encoder package changed during encoding")
        for record, row in zip(records, contract["coordinates"]):
            record["x_m"] = float(row["x_m"])
            record["representation"] = "Volume Mesh"
            record["initialized"] = False
        manifest = {
            "schema_version": 1, "status": "validated", "completion_marker": "encode-complete",
            "export_id": "mesh-x-4k",
            "encoder_package_sha256": encoder_metadata,
            "mesh_contract": {"axis": "X", "representation": "Volume Mesh", "field": None, "direction": "upper-X to lower-X", "initialized": False},
            "created_at": datetime.now(timezone.utc).isoformat(), "source": SOURCE,
            "render_config_sha256": contract["config_sha256"], "render_config": contract["config"],
            "render_metadata_sha256": source_metadata, "lossless_frames_retained": True,
            "frame_count": FRAME_COUNT, "fps": FPS, "duration_seconds": 15,
            "frames": records, "variants": variants,
            "master_role": "high-quality lossy 4K H.264; lossless PNG originals remain in render frames directory",
            "colour_limit": "PNG colour profile unverified; MP4 transfer/primaries tags describe the intended display rendition, not proof of calibrated source colour or a colourimetric master",
            "validation": "all PNGs and both MP4s fully decoded; dimensions, count, fps, duration, codec, faststart and SHA-256 checked; complete only with matching encode-complete hash and no encode-failed.json",
        }
        manifest_path = output / "manifest.json"
        with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(manifest, stream, indent=2, allow_nan=False)
            stream.write("\n")
        with (output / "encode-complete").open("x", encoding="ascii", newline="\n") as stream:
            stream.write(sha256_file(manifest_path) + "\n")
    except BaseException as exc:
        # Outputs are intentionally preserved for inspection, but never marked complete.
        with (output / "encode-failed.json").open("x", encoding="utf-8") as stream:
            json.dump({"status": "failed", "error": str(exc), "complete": False}, stream)
        raise
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-dir", required=True, type=Path)
    parser.add_argument("--output-parent", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    try:
        output = encode(args.render_dir, args.output_parent, Tools(args.ffmpeg, args.ffprobe))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Encoding refused or failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": "complete", "output_directory": str(output)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
