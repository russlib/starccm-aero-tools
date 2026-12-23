"""Local-only encoder for the guarded, axis/quantity-bound completed result sweep.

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
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from uuid import uuid4

SOURCE = {
    "path": "@@SOURCE_PATH@@", "job": "@@SOURCE_JOB@@", "iteration": @@SOURCE_ITERATION@@, "cells": @@SOURCE_CELLS@@,
    "bytes": @@SOURCE_BYTES@@,
    "sha256": "@@SOURCE_SHA256@@",
}
FRAME_COUNT, FPS, WIDTH, HEIGHT = @@FRAME_COUNT@@, 30, 3840, 2160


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
    with path.open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def _require(value: bool, message: str):
    if not value:
        raise ValueError(message)


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _velocity_fallback_max(air, factor):
    """factor x |Air_Speed| rounded to the nearest whole m/s (halves up), or None: ExportResultSweep4K.velocityFallbackMax."""
    if not (isinstance(air, list) and len(air) == 3 and all(_finite(v) for v in air)):
        return None
    upper = math.floor(factor * math.sqrt(air[0] * air[0] + air[1] * air[1] + air[2] * air[2]) + .5)
    return float(upper) if math.isfinite(upper) and upper > 0 else None


def _velocity_range(auto, saved, fallback_max):
    """([min, max], source) the macro must have applied, or None: mirrors ExportResultSweep4K.velocitySweepRange."""
    fixed_min, fixed_max = auto in ("NONE", "MAX"), auto in ("NONE", "MIN")
    low, high = (saved if isinstance(saved, list) and len(saved) == 2 else [None, None])
    low = float(low) if _finite(low) else math.nan
    high = float(high) if _finite(high) else math.nan
    problem = (auto is None or not (fixed_min or fixed_max) or (fixed_min and not low >= 0) or (fixed_max and not high >= 0))
    if not problem:
        lower, upper = (low if fixed_min else 0.0), (high if fixed_max else fallback_max)
        if upper is None:
            return None
        if upper > lower:
            return [lower, upper], ("saved" if fixed_min and fixed_max else "saved-min" if fixed_min else "saved-max")
    if fallback_max is None:
        return None
    return [0.0, fallback_max], "fallback"


# A half-car render keeps its historical wording. A full-domain render (the macro detects it from the solved sim) carries the
# contract's full_domain wording and legend, and evidence that must satisfy the contract's own rule and agree with the render's
# recorded clipping bounds, crop and camera; nothing in it is taken on trust.
HALF_DOMAIN = "actual simulated half-domain, no mirroring"
CROP_PAD_Y_M = 0.15  # the macro's sweep crop pads the car by 0.15 m on both sides in y


def _pair(value):
    return isinstance(value, list) and len(value) == 2 and all(_finite(x) for x in value) and value[0] < value[1]


def _triple(value):
    return isinstance(value, list) and len(value) == 3 and all(_finite(x) for x in value)


def _box(value):
    return (isinstance(value, list) and len(value) == 4 and all(_finite(x) for x in value) and
            value[0] < value[1] and value[2] < value[3])


def _overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]


def _close(a, b):
    return abs(a - b) <= 1e-9


def _section_frame(config, axis):
    """The section crop on screen [x0, x1, y0, y1], from the recorded crop and parallel camera (right +u, up +v)."""
    low, high, focal, scale = (config.get(k) for k in ("crop_lower_xyz_m", "crop_upper_xyz_m", "camera_focal", "parallel_scale"))
    _require(_triple(low) and _triple(high) and _triple(focal) and _finite(scale) and scale > 0, "Full-domain render lacks its crop or camera")
    u, v = (1 if axis == 0 else 0), (1 if axis == 2 else 2)
    width, height = 2 * scale * WIDTH / HEIGHT, 2 * scale
    return [.5 + (low[u] - focal[u]) / width, .5 + (high[u] - focal[u]) / width,
            .5 + (low[v] - focal[v]) / height, .5 + (high[v] - focal[v]) / height]


def _simulated_domain(config: dict, target: dict) -> tuple[str, list]:
    """Return the render's frame data_domain and expected legend position."""
    if config.get("data_domain") == HALF_DOMAIN and "simulated_domain" not in config and "legend_layout" not in config:
        return "actual simulated half-domain", target.get("legend_position")
    full = target.get("full_domain")
    _require(isinstance(full, dict) and config.get("data_domain") == full.get("data_domain"), "Unexpected production render data_domain")
    evidence = config.get("simulated_domain")
    _require(isinstance(evidence, dict) and evidence.get("kind") == "full" and evidence.get("rule") == full["detection"] and
             all(evidence.get(k) == full[k] for k in ("tolerance_m", "car_side_m")),
             "Full-domain render lacks its simulated_domain evidence")
    tolerance, side = full["tolerance_m"], full["car_side_m"]
    car, fluid, symmetries = evidence.get("car_y_m"), evidence.get("fluid_y_m"), evidence.get("symmetry_boundaries")
    # Symmetry boundaries: every extent known, none on y=0, derived from the recorded extents (the flags must agree).
    known = isinstance(symmetries, list) and all(isinstance(b, dict) and isinstance(b.get("y_m"), list) and len(b["y_m"]) == 2 and
                                                  all(_finite(y) for y in b["y_m"]) for b in symmetries)
    on_y0 = [abs(b["y_m"][0]) <= tolerance and abs(b["y_m"][1]) <= tolerance for b in symmetries] if known else []
    _require(known and not any(on_y0) and all(b.get("on_y0") is False for b in symmetries) and
             evidence.get("y0_symmetry_boundaries") == 0 and evidence.get("unknown_symmetry_boundaries") == 0 and
             _pair(car) and _pair(fluid) and car[0] <= -side and car[1] >= side and
             fluid[0] < car[0] - tolerance and fluid[1] > car[1] + tolerance,
             "Full-domain evidence differs from the detection rule")
    # The same car and fluid bounds produced the recorded crop and clipping evidence.
    axis = target["axis_index"]
    crop_low, crop_high = config.get("crop_lower_xyz_m"), config.get("crop_upper_xyz_m")
    _require(_triple(crop_low) and _triple(crop_high) and _close(crop_low[1], car[0] - CROP_PAD_Y_M) and
             _close(crop_high[1], car[1] + CROP_PAD_Y_M), "Full-domain car bounds differ from the recorded crop")
    clip = config.get("pressure_axis_clip")
    if clip is not None:
        low, high = clip.get("volume_lower_xyz_m") if isinstance(clip, dict) else None, clip.get("volume_upper_xyz_m") if isinstance(clip, dict) else None
        _require(_triple(low) and _triple(high) and _close(low[1], fluid[0]) and _close(high[1], fluid[1]),
                 "Full-domain fluid bounds differ from the recorded clipping bounds")
    # The section, recomputed from the recorded crop and camera, inside the frame margin and clear of the reserved areas; the
    # legend wherever the macro placed it beside the section, but inside the image, above the label band and clear of both.
    layout = config.get("legend_layout")
    _require(isinstance(layout, dict) and _finite(layout.get("legend_x")) and layout.get("label_band_top") == full["label_band_top"],
             "Full-domain legend layout missing or moved")
    section, boxes = layout.get("section_frame_x0_x1_y0_y1"), layout.get("boxes_x0_x1_y0_y1")
    expected = _section_frame(config, axis)
    _require(_box(section) and all(_close(a, b) for a, b in zip(section, expected)), "Full-domain section frame differs from the recorded crop and camera")
    margin, reserved = full["frame_margin"], list(full["reserved_x0_x1_y0_y1"].values())
    _require(section[0] >= margin - 1e-9 and section[1] <= 1 - margin + 1e-9 and section[2] >= margin - 1e-9 and section[3] <= 1 - margin + 1e-9 and
             not any(_overlaps(section, r) for r in reserved), "Full-domain section leaves the frame margin or covers the caption, triad or watermark")
    _require(isinstance(boxes, list) and len(boxes) == 2 and all(_box(b) for b in boxes) and _close(boxes[0][0], layout["legend_x"]) and
             all(0 <= b[0] and b[1] <= 1 and full["label_band_top"] <= b[2] and b[3] <= 1 for b in boxes) and
             not any(_overlaps(b, section) or any(_overlaps(b, r) for r in reserved) for b in boxes),
             "Full-domain legend overlaps the section or leaves the frame")
    return full["frame_data_domain"], [layout["legend_x"], full["legend_y"]]


def manifest_target(package):
    return _json(package / "manifest.json")["targets"][0]


def _validate_contract(render: Path, package: Path) -> dict:
    _require(manifest_target(package) not in ("streamline-stills", "streamline-stills-velocity", "bottom-stills-pressure",
                                               "bottom-stills-wall-shear-stress", "bottom-stills-rear-wing-pressure",
                                               "bottom-stills-rear-wing-wall-shear-stress", "rear-stills-rear-wing-pressure",
                                               "rear-stills-rear-wing-wall-shear-stress"), "Stills have no video encoder")
    _require(not (render / "preview-complete").exists(), "Preview output cannot be encoded as a full export")
    manifest = _json(package / "manifest.json")
    for key, value in SOURCE.items():
        _require(manifest["expected_source"].get(key) == value, f"Package source {key} differs from pinned identity")
    config_hash = sha256_file(render / "render-config.json")
    _require((render / "render-config.sha256").read_text().strip() == config_hash, "Render configuration hash mismatch")
    config = _json(render / "render-config.json")
    sweep = config.get("sweep_id")
    _require(sweep == "@@TARGET@@" and manifest["targets"] == ["@@TARGET@@"], "Unknown axis/quantity contract")
    target_path = package / "contracts" / (sweep + ".json")
    target = _json(target_path)
    _require(type(target.get("frames")) is int and target["frames"] == FRAME_COUNT,
             "Target frame count differs from pinned encoder")
    _require(sha256_file(target_path) == config.get("target_contract_sha256"), "Target contract identity mismatch")
    required = {"source_job": SOURCE["job"], "source_path": SOURCE["path"], "source_bytes": SOURCE["bytes"], "source_sha256": SOURCE["sha256"],
        "iteration": SOURCE["iteration"], "cells": SOURCE["cells"], "width": WIDTH, "height": HEIGHT,
        "frames": FRAME_COUNT, "fps": FPS, "axis": target["axis"], "quantity": target["quantity"],
        "units": target["units"], "saved_scene": target["scene"], "saved_displayer": target["saved_displayer"],
        "screen_right": target["screen_right"], "screen_up": target["screen_up"],
        "export_representation": target["representation"], "car_boundary_count": target["car_boundary_count"],
        "spatial_sweep": True, "body_visible": False}
    for key, value in required.items():
        _require(config.get(key) == value, f"Unexpected production render {key}")
    frame_domain, legend_position = _simulated_domain(config, target)
    # The render records the saved plane's actual name; it must be one of the contract's exact accepted names.
    names = target.get("saved_input_names", [target["saved_input"]])
    _require(isinstance(names, list) and target["saved_input"] in names and all(isinstance(n, str) and n for n in names) and
             config.get("saved_input") in names, "Unexpected production render saved_input")
    # The car region keeps its own name; the section plane cuts every fluid region (main and porous). Configs written
    # before multi-region support carry no plane region list and the exact Region 1 contract.
    regions, region = config.get("plane_regions", ["Region 1"]), config.get("saved_region")
    _require(isinstance(regions, list) and len(regions) >= 1 and all(isinstance(n, str) and n for n in regions) and
             len(set(regions)) == len(regions) and isinstance(region, str) and region in regions, "Unexpected production render saved_region")
    proof = config.get("representation_resolution", {})
    chain = proof.get("chain")
    saved = {"name": config.get("saved_representation"), "class": config.get("saved_representation_class")}
    volume = {"name": "Volume Mesh", "class": "star.common.FvRepresentation"}
    known_saved = saved == volume or saved == {"name": "Latest Surface/Volume", "class": "star.meshing.LatestMeshProxyRepresentation"}
    _require(known_saved and proof.get("method") == "bounded ProxyRepresentation.getRepresentation chain; installed SDK resolve semantics" and
             proof.get("max_hops") == 8 and proof.get("status") == "resolved" and proof.get("resolved_to_volume_mesh") is True and
             proof.get("resolved") == volume and isinstance(chain, list) and 1 <= len(chain) <= 8 and
             chain[0] == saved and chain[-1] == volume and all(isinstance(item, dict) and set(item) == {"name", "class"} and
             all(isinstance(v, str) and v for v in item.values()) for item in chain) and
             len({(item["name"], item["class"]) for item in chain}) == len(chain), "Unverified saved representation resolution")
    _require(config.get("field_class", "").endswith("." + target["field_class_simple_name"]), "Wrong scalar field class")
    _require(isinstance(config.get("field"), str) and bool(config["field"]), "Missing saved function identity")
    _require(isinstance(config.get("saved_plane_frame"), str) and "[star.common.LabCoordinateSystem]" in config["saved_plane_frame"], "Unverified saved plane frame")
    normal = config.get("saved_plane_normal")
    _require(isinstance(normal, list) and len(normal) == 3 and all(_finite(x) for x in normal), "Invalid saved normal")
    norm = math.sqrt(sum(x*x for x in normal))
    _require(norm > 0 and abs(abs(normal[target["axis_index"]])/norm - 1) <= 1e-8, "Wrong saved normal axis")
    limits = config.get("range")
    _require(isinstance(limits, list) and len(limits) == 2 and all(_finite(x) for x in limits) and limits[0] < limits[1], "Invalid fixed scalar range")
    # A pressure sweep records its look: the scalar plane (contract range) or the saved LIC look (its own saved fixed range).
    lic = False
    if sweep.startswith("pressure-"):
        look = config.get("pressure_look")
        _require(isinstance(look, dict) and look.get("look") in ("scalar", "lic") and look.get("lic_displayer", target["lic_displayer"]) == target["lic_displayer"],
                 "Pressure look differs from the contract")
        lic = look["look"] == "lic"
        if lic:
            _require(look.get("path") == "saved-scene" and look.get("scene") == target["lic_look"]["scene"] == target["scene"] and
                     look.get("saved_displayer") == target["lic_displayer"] and look.get("display_mode") == "VECTOR_DISPLAY_MODE_LIC" and
                     look.get("colour_mode") == "SCALAR" and look.get("colour_field") == config.get("field") and look.get("range") == limits and
                     look.get("colourmap") == config.get("colourmap") and look.get("colourmap_reverse") is config.get("colourmap_reverse") and
                     look.get("vector_field") == "Velocity" and isinstance(look.get("lic"), dict), "Pressure LIC look differs from the contract")
        else:
            _require(look.get("path") == "scalar-plane" and look.get("saved_displayer") == target["saved_displayer"] and look.get("lic_displayer_saved") is False,
                     "Pressure look differs from the contract")
    if target["range"] is not None and not lic:
        _require(limits == target["range"], "Wrong pressure display range")
    elif sweep == "vorticity-x":
        _require(config.get("component_root_presentation") == "Vorticity" and config.get("component_root_class") == "star.flow.VorticityVectorFunction" and config.get("component_root") == "VorticityVector" and config.get("component_index") == 0 and config.get("component_object_matches") is True and
                 config.get("component_frame") == "Laboratory; exact built-in VorticityVectorFunction, root component0 object identity, installed SDK default-component contract", "Unverified vorticity component/frame")
    if sweep.startswith("velocity-"):
        _require(config.get("velocity_root") == "Velocity" and
                 config.get("velocity_magnitude_object_matches") is True, "Unverified built-in velocity magnitude")
        look, policy = config.get("velocity_look"), target["velocity_look"]
        _require(isinstance(look, dict) and look.get("path") in ("saved-scene", "saved-scene-partial", "explicit") and
                 look.get("requested_scene") == policy["scene"] and look.get("display_mode") == "VECTOR_DISPLAY_MODE_LIC" and
                 look.get("colour_mode") == policy["colour_mode"] and look.get("colour_field") == config.get("field") and
                 look.get("colourmap") == policy["colourmap"] and
                 config.get("colourmap") == policy["colourmap"] and config.get("colourmap_reverse") is False and
                 look.get("range") == limits, "Velocity plane look differs from the contract")
        # The range is rederived from what the macro read (saved auto mode and fixed SI endpoints, Air_Speed), so a range
        # that does not follow the contract's rule (a fixed 0-25, a misread unit, a mislabelled source) is never encoded.
        fallback = _velocity_fallback_max(look.get("air_speed_si_m_s"), policy["range_fallback_air_speed_factor"])
        expected = _velocity_range(look.get("saved_range_auto"), look.get("saved_range"), fallback)
        _require(expected is not None and [float(v) for v in limits] == expected[0] and look.get("range_source") == expected[1] and
                 (look.get("fallback_max_m_s") == fallback if fallback is not None else isinstance(look.get("fallback_max_m_s"), str)) and
                 # A missing or unusable Air_Speed is null with its reason, accepted only when no side took the fallback max.
                 (look.get("air_speed_problem") is None if fallback is not None else
                  look.get("air_speed_si_m_s") is None and isinstance(look.get("air_speed_problem"), str) and bool(look["air_speed_problem"])),
                 "Velocity range differs from the saved range rule")
        labels, texts = look.get("legend_labels"), look.get("legend_label_texts")
        _require(isinstance(labels, int) and 3 <= labels <= 6 and isinstance(texts, list) and len(texts) == labels and
                 all(isinstance(t, str) and t for t in texts) and len(set(texts)) == labels and
                 isinstance(look.get("legend_label_format"), str) and re.fullmatch(r"%\.[0-6]f", look["legend_label_format"]) is not None,
                 "Velocity legend labels are not distinct")
    _require(_finite(config.get("coordinate_start_m")) and _finite(config.get("coordinate_end_m")) and
             config["coordinate_start_m"] > config["coordinate_end_m"], "Invalid upper-to-lower sweep bounds")
    if sweep.startswith(("pressure-", "velocity-")):
        clip = config.get("pressure_axis_clip")
        _require(isinstance(clip, dict), "Missing pressure axis clipping evidence")
        low, high = clip.get("volume_lower_xyz_m"), clip.get("volume_upper_xyz_m")
        _require(all(isinstance(v, list) and len(v) == 3 and all(_finite(x) for x in v) for v in (low, high)) and
                 all(a < b for a, b in zip(low, high)), "Invalid pressure fluid bounds")
        crop_low, crop_high = config.get("crop_lower_xyz_m"), config.get("crop_upper_xyz_m")
        _require(all(isinstance(v, list) and len(v) == 3 and all(_finite(x) for x in v) for v in (crop_low, crop_high)) and
                 all(a < b for a, b in zip(crop_low, crop_high)), "Invalid pressure camera crop bounds")
        axis = target["axis_index"]
        requested_low, requested_high = clip.get("requested_end_m"), clip.get("requested_start_m")
        _require(_finite(requested_low) and _finite(requested_high) and requested_low < requested_high and
                 requested_low == crop_low[axis] and requested_high == crop_high[axis], "Pressure requested axis differs from padded crop")
        inset = target["axis_boundary_inset_m"]
        expected_end = low[axis] + inset if requested_low <= low[axis] else requested_low
        expected_start = high[axis] - inset if requested_high >= high[axis] else requested_high
        _require(clip.get("policy") == target["axis_clip_policy"] and clip.get("inset_m") == inset and
                 clip.get("legend_position") == legend_position and
                 clip.get("lower_clamped") is (requested_low <= low[axis]) and clip.get("upper_clamped") is (requested_high >= high[axis]) and
                 low[axis] < expected_end < expected_start < high[axis] and
                 clip.get("export_start_m") == expected_start == config["coordinate_start_m"] and
                 clip.get("export_end_m") == expected_end == config["coordinate_end_m"], "Pressure clipping formula/legend mismatch")
        _require(sha256_file(render / "pressure-axis-bounds.txt") == clip.get("bounds_metadata_sha256"), "Pressure bounds inspection hash mismatch")
    for filename, key in (("quantity-metadata.txt", "quantity_metadata_sha256"), ("saved-scene-metadata.txt", "scene_metadata_sha256")):
        _require(sha256_file(render / filename) == config.get(key), "Saved quantity/scene inspection hash mismatch")
    expected_marker = f"{FRAME_COUNT} frames; iteration and cell count unchanged; config {config_hash}"
    _require((render / "render-complete").read_text().strip() == expected_marker, "Missing/mismatched completed render marker")
    if sweep.startswith("velocity-") or lic:
        # A LIC vector displayer has no fill; its display mode is re-read after the first frame instead.
        _require((render / "display-mode-after-print.json").is_file(), "Missing LIC display mode check")
        drawn = _json(render / "display-mode-after-print.json")
        _require(drawn.get("display_mode_after_print") == "VECTOR_DISPLAY_MODE_LIC" and drawn.get("checked") == "after_first_frame" and
                 drawn.get("render_config_sha256") == config_hash, "LIC display mode check missing or mismatched")
    else:
        _require((render / "effective-fill.json").is_file(), "Missing effective Smooth Filled contour check")
        fill = _json(render / "effective-fill.json")
        _require(fill.get("effective_fill") == "NODE_FILLED" and fill.get("effective_fill_checked") == "after_first_frame" and
                 fill.get("render_config_sha256") == config_hash, "Effective Smooth Filled contour check missing or mismatched")
    job = _json(render / "job-complete")
    for key, value in {"mode": "render", "source_job": SOURCE["job"], "source_path": SOURCE["path"], "iteration": SOURCE["iteration"], "cells": SOURCE["cells"], "source_sha256": SOURCE["sha256"], "source_bytes": SOURCE["bytes"],
                       "render_config_sha256": config_hash, "sweep_id": sweep, "target_contract_sha256": config["target_contract_sha256"]}.items():
        _require(job.get(key) == value, f"Post-render source/target verification failed: {key}")
    _require(sha256_file(render / "package.sha256") == config.get("runtime_package_sha256") == job.get("runtime_package_sha256"), "Frozen runtime package identity mismatch")
    macro_hash = config.get("macro_sha256")
    _require(isinstance(macro_hash, str) and len(macro_hash) == 64 and all(char in "0123456789abcdef" for char in macro_hash) and
             job.get("executed_macro_sha256") == macro_hash, "Executed macro identity mismatch")
    with (render / "frame-metadata.csv").open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    _require(len(rows) == FRAME_COUNT, f"Expected exactly {FRAME_COUNT} coordinate metadata rows")
    for index, row in enumerate(rows):
        coordinate = config["coordinate_start_m"] + (config["coordinate_end_m"]-config["coordinate_start_m"]) * index/(FRAME_COUNT-1)
        _require(row.get("frame") == str(index) and row.get("job") == SOURCE["job"] and row.get("iteration") == str(SOURCE["iteration"]) and
                 row.get("quantity") == target["quantity"] and row.get("units") == target["units"] and row.get("axis") == target["axis"] and
                 row.get("sweep_id") == sweep and row.get("data_domain") == frame_domain, f"Wrong axis/quantity frame metadata at index {index}")
        recorded = float(row["coordinate_m"])
        _require(math.isfinite(recorded) and abs(recorded-coordinate) <= 1e-8, f"Wrong sweep coordinate at index {index}")
    return {"config": config, "config_sha256": config_hash, "coordinates": rows, "target": target}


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


def _slurm_job() -> str:
    """This encode's own job. The manifest records it so the directory binds to the job that wrote it, never a later retry."""
    value = os.environ.get("SLURM_JOB_ID", "")
    _require(re.fullmatch(r"[1-9][0-9]{0,17}", value) is not None, "Encoded output must be written by a Slurm job")
    return value


def _lic_render(render: Path, contract: dict) -> bool:
    """Whether the validated render drew a LIC vector displayer, which records its display mode instead of a fill."""
    look = _json(render / "render-config.json").get("pressure_look")
    return contract["target"]["sweep_id"].startswith("velocity-") or (isinstance(look, dict) and look.get("look") == "lic")


def encode(render_dir: Path, output_parent: Path | None = None, tools: Tools = Tools(), package: Path | None = None) -> Path:
    render = render_dir.resolve(strict=True)
    package = (package or Path(__file__).parent).resolve(strict=True)
    for executable in (tools.ffmpeg, tools.ffprobe):
        _require(shutil.which(executable) is not None, f"Missing executable: {executable}")
    contract = _validate_contract(render, package)
    metadata_names = ["render-config.json", "render-config.sha256", "render-complete", "job-complete",
                      "quantity-metadata.txt", "saved-scene-metadata.txt", "package.sha256", "frame-metadata.csv",
                      "display-mode-after-print.json" if _lic_render(render, contract) else "effective-fill.json"]
    if contract["target"]["sweep_id"] in ("pressure-x", "pressure-y", "pressure-z"):
        metadata_names.append("pressure-axis-bounds.txt")
    source_metadata = {name: sha256_file(render / name) for name in metadata_names}
    encoder_files = ["encode_video.py", "encode.sh", "manifest.json", "contracts/" + contract["target"]["sweep_id"] + ".json"]
    encoder_metadata = {name: sha256_file(package / name) for name in encoder_files}
    master_spec = VideoSpec(WIDTH, HEIGHT, FRAME_COUNT, FPS, 16)
    records = _validate_frames(render / "frames", master_spec, tools)
    parent = (output_parent or render).resolve(strict=True)
    _require(parent.is_dir(), "Output parent must be an existing directory")
    output = parent / ("encoded-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12])
    output.mkdir(exist_ok=False)
    try:
        variants = [
            _encode_variant(render / "frames", output / (contract["target"]["sweep_id"] + "-4k.mp4"), master_spec, tools),
            _encode_variant(render / "frames", output / (contract["target"]["sweep_id"] + "-1080p.mp4"), VideoSpec(1920, 1080, FRAME_COUNT, FPS, 18), tools),
        ]
        for record in records:
            _require(sha256_file(render / "frames" / record["name"]) == record["sha256"], "PNG input changed during encoding")
        for name, digest in source_metadata.items():
            _require(sha256_file(render / name) == digest, "Render metadata changed during encoding")
        for name, digest in encoder_metadata.items():
            _require(sha256_file(package / name) == digest, "Encoder package changed during encoding")
        for record, row in zip(records, contract["coordinates"]):
            record["coordinate_m"] = float(row["coordinate_m"])
            record["axis"] = row["axis"]
            record["quantity"] = row["quantity"]
            record["units"] = row["units"]
        manifest = {
            "schema_version": 1, "status": "validated", "completion_marker": "encode-complete", "encode_job": _slurm_job(),
            "export_id": contract["target"]["sweep_id"] + "-4k",
            "axis_quantity_contract": contract["target"],
            "encoder_package_sha256": encoder_metadata,
            "created_at": datetime.now(timezone.utc).isoformat(), "source": SOURCE,
            "render_config_sha256": contract["config_sha256"], "render_config": contract["config"],
            "render_metadata_sha256": source_metadata, "lossless_frames_retained": True,
            "frame_count": FRAME_COUNT, "fps": FPS, "duration_seconds": FRAME_COUNT / FPS,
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
