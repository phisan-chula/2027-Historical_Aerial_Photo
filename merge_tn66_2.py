#!/usr/bin/env python3
"""Merge TN 66-2 calibration tables. Run from the project root, Python 3.9+.

Outputs: CalibrCamera_TN66-2.csv and CalibrCamera_TN66-2_anomalies.csv.
Raw values are kept as strings. Missing angles are never interpolated.
Exit 0 includes review warnings. Exit 1 indicates a failed merge.
"""
import argparse
import csv
import io
import math
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

BASE = ["CAMERA", "LENS & CONE", "CFL", "TANG DIST", "AWAR", "DATE"]
META = ["camera_model", "source_file", "source_line"]
OUT = Path("CalibrCamera_TN66-2.csv")
LOG = OUT.with_name(OUT.stem + "_anomalies.csv")


def header(value):
    name = " ".join(value.lstrip("\ufeff• ").upper().split())
    name = re.sub(r"\s*&\s*", " & ", name)
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:[°º]|DEG)?", name)
    if match:
        return format(float(match[1]), "g") + "°"
    return name


def save(path, columns, rows):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8",
                            newline="", delete=False) as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    Path(stream.name).replace(path)


class CameraMerger:
    def __init__(self, directory):
        self.directory = directory
        self.rows = []
        self.columns = set()
        self.issues = []
        self.seen = {}
        self.failed = False

    def flag(self, code, detail):
        self.issues.append(dict(source_file=self.file.name, source_line=self.line,
                                camera_model=self.model, CAMERA=self.camera,
                                issue=code, detail=detail))

    def schema(self, cells):
        names = []
        for index, cell in enumerate(cells, 1):
            name = header(cell)
            if name and name in names:
                self.flag("duplicate_header", f"{name} at column {index}")
                name = f"{name}__{index}"
            while name and name in names:
                name += "_"
            names.append(name)
        if "CAMERA" not in names:
            raise ValueError("No CAMERA header")
        for key in ("LENS & CONE", "CFL", "AWAR", "DATE"):
            if key not in names:
                self.flag("missing_header", key)
        if not any(n.endswith("°") for n in names):
            self.flag("no_angle_headers", str(cells))
        for n in filter(None, names):
            if n not in BASE + ["NOTES"] and not n.endswith("°"):
                self.flag("extra_header", n)
            self.columns.add(n)
        return names

    def validate(self, row):
        if self.camera and not any(v for k, v in row.items() if k != "CAMERA"):
            self.flag("camera_only", "No calibration data")
            return
        missing = [k for k, v in row.items() if not v and
                   (k in BASE or k.endswith("°"))]
        if missing:
            self.flag("missing_values", ", ".join(missing))
        for key, value in row.items():
            if not value:
                continue
            if key == "DATE":
                for fmt in ("%m/%d/%y", "%m/%d/%Y", "%Y-%m-%d"):
                    try:
                        datetime.strptime(value, fmt)
                        break
                    except ValueError:
                        continue
                else:
                    self.flag("check_date", value)
            if key in ("CFL", "AWAR", "TANG DIST") or key.endswith("°"):
                try:
                    x = float(value)
                    if not math.isfinite(x) or (key in ("CFL", "AWAR") and x <= 0):
                        raise ValueError
                except ValueError:
                    self.flag("invalid_numeric", f"{key}={value}")
        if self.camera:
            key = (self.model, self.camera)
            if key in self.seen:
                self.flag("repeated_camera", "First at " + self.seen[key])
            self.seen.setdefault(key, f"{self.file.name}:{self.line}")

    def read_file(self):
        raw = self.file.read_bytes()
        try:
            data = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = raw.decode("cp1252")
            self.flag("encoding", "Decoded as Windows-1252")
        reader = csv.reader(io.StringIO(data, newline=""), strict=True)
        names = None
        count = 0
        while True:
            self.line = reader.line_num + 1
            self.camera = ""
            cells = next(reader, None)
            if cells is None:
                break
            cells = [v.strip() for v in cells]
            if not any(cells):
                continue
            if names is None or header(cells[0]) == "CAMERA":
                if names is not None:
                    self.flag("repeated_header", "Updated column mapping")
                names = self.schema(cells)
                continue
            index = names.index("CAMERA")
            self.camera = cells[index] if index < len(cells) else ""
            if len(cells) != len(names):
                self.flag("row_width", f"Expected {len(names)}, got {len(cells)}. Check alignment.")
            row = {}
            for i in range(max(len(cells), len(names))):
                value = cells[i] if i < len(cells) else ""
                name = names[i] if i < len(names) else ""
                if not name:
                    if not value:
                        continue
                    name = f"UNNAMED_{i+1}"
                    while name in names or name in row:
                        name += "_"
                    self.flag("unlabelled_data", f"{name}={value}")
                    self.columns.add(name)
                row[name] = value
            self.validate(row)
            row.update(camera_model=self.model, source_file=self.file.name,
                       source_line=self.line)
            self.rows.append(row)
            count += 1
        if not count:
            self.flag("no_records", "Empty or header-only file")
        print(f"{self.file.name}: {count} rows")

    def run(self):
        paths = sorted(p for p in self.directory.glob("*.csv")
                       if p.is_file() and p.resolve() not in {OUT.resolve(), LOG.resolve()})
        if not paths:
            raise SystemExit(f"No input CSVs in {self.directory.resolve()}")
        for path in paths:
            self.file, self.line, self.camera = path, 1, ""
            self.model = path.stem.rpartition("_")[2].strip().upper()
            if "_" not in path.stem or not self.model:
                self.model = "UNKNOWN"
                self.flag("filename", "Expected prefix_MODEL.csv")
            try:
                self.read_file()
            except (OSError, ValueError, csv.Error) as exc:
                self.failed = True
                self.flag("file_error", str(exc))
        save(LOG, ["source_file", "source_line", "camera_model", "CAMERA",
                   "issue", "detail"], self.issues)
        print(f"{len(self.issues)} review flags in {LOG}",
              dict(Counter(i["issue"] for i in self.issues)))
        if self.failed or not self.rows:
            sys.exit("Merge incomplete. Main CSV left unchanged. See anomaly report.")
        angles = sorted((n for n in self.columns if re.fullmatch(r"\d+(?:\.\d+)?°", n)),
                        key=lambda n: float(n[:-1]))
        extras = sorted(self.columns.difference(BASE + angles + ["NOTES"]))
        fields = META[:1] + BASE + angles + ["NOTES"] + extras + META[1:]
        save(OUT, fields, self.rows)
        print(f"{len(paths)} files, {len(self.rows)} rows written to {OUT}")
        print(dict(Counter(r["camera_model"] for r in self.rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("TN_66_2_CALIBR_MIL_CAM"))
    CameraMerger(parser.parse_args().directory).run()
