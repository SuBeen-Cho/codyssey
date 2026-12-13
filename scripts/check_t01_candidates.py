"""규격 검사 명령: fixtures/t01_candidates 의 파일을 Pillow 로 열어 형식(PNG), 크기(1024x1024), 색상 모드(RGB/RGBA)를 확인한다.

실행 예: python scripts/check_t01_candidates.py
- 규격 탈락(format_mismatch, size_mismatch, mode_mismatch)은 기록하고 정상 종료(0)한다.
- 구조 오류(파일 없음, 같은 장면·버전이 두 개, 정해지지 않은 버전, 깨진 이미지)는
  탈락 사유에 넣지 않고 [Fail] 줄로 알린 뒤 0이 아닌 종료 코드(1)로 끝낸다.
"""
import argparse
import json
import os
import re
import sys
import tempfile

from PIL import Image

SCENES = ["scene_%02d" % i for i in range(1, 7)]
VERSIONS = ("v1", "v2", "v3")
EXPECTED_SIZE = (1024, 1024)
ALLOWED_MODES = ("RGB", "RGBA")
CANDIDATE_DIR = os.path.join("fixtures", "t01_candidates")
REPORT_PATH = os.path.join("reports", "spec_check.json")

# scene_01__prompt_v1.png, scene_01__prompt_v1_copy.png, scene_01__prompt_v4.jpg 같은 이름을 모두 읽는다
NAME_RE = re.compile(r"^(scene_\d{2})__prompt_(v\d+)(.*)\.([A-Za-z0-9]+)$")


def write_json_atomic(path, data):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def open_image_checked(path):
    """verify() 로 파일 구조를, 다시 열어 load() 로 픽셀까지 읽는다. 실패하면 예외를 낸다."""
    with Image.open(path) as img:
        img.verify()
    with Image.open(path) as img:
        img.load()
        return img.format, img.size, img.mode


def spec_reasons(fmt, ext, size, mode):
    reasons = []
    if fmt != "PNG" or ext.lower() != "png":
        reasons.append("format_mismatch")
    if tuple(size) != EXPECTED_SIZE:
        reasons.append("size_mismatch")
    if mode not in ALLOWED_MODES:
        reasons.append("mode_mismatch")
    return reasons


def scan(folder):
    """폴더의 후보 파일을 (장면, 버전) 별로 모은다. 이름 규칙에 맞지 않는 파일은 무시한다."""
    groups = {}
    if not os.path.isdir(folder):
        return groups
    for name in sorted(os.listdir(folder)):
        m = NAME_RE.match(name)
        if not m:
            continue
        scene, version, _tail, _ext = m.groups()
        groups.setdefault((scene, version), []).append(name)
    return groups


def check(root):
    """검사 결과(records, 출력 줄, 구조 오류 목록)를 돌려준다."""
    folder = os.path.join(root, CANDIDATE_DIR)
    groups = scan(folder)
    records, lines, errors = [], [], []

    for (scene, version), names in sorted(groups.items()):
        if scene not in SCENES:
            errors.append("알 수 없는 장면 %s (%s)" % (scene, ", ".join(names)))
        if version not in VERSIONS:
            errors.append("알 수 없는 버전 %s (%s)" % (version, ", ".join(names)))
        if len(names) > 1:
            errors.append("장면과 버전 중복 %s %s (%s)" % (scene, version, ", ".join(names)))

    for scene in SCENES:
        for version in VERSIONS:
            asset_id = "%s__prompt_%s" % (scene, version)
            names = groups.get((scene, version), [])
            if not names:
                msg = "누락 파일 %s" % "/".join(["fixtures", "t01_candidates", asset_id + ".png"])
                errors.append(msg)
                lines.append("[Fail] " + msg)
                continue
            if len(names) > 1:
                lines.append("[Fail] 장면과 버전 중복 %s (%s)" % (asset_id, ", ".join(names)))
                continue
            name = names[0]
            ext = name.rsplit(".", 1)[-1]
            try:
                fmt, size, mode = open_image_checked(os.path.join(folder, name))
            except Exception as exc:
                msg = "열리지 않거나 잘린 이미지 %s (%s)" % (name, type(exc).__name__)
                errors.append(msg)
                lines.append("[Fail] " + msg)
                continue
            reasons = spec_reasons(fmt, ext, size, mode)
            records.append({
                "asset_id": asset_id,
                "spec_pass": not reasons,
                "reasons": reasons,
                "file": "/".join(["fixtures", "t01_candidates", name]),
                "format": fmt,
                "width": size[0],
                "height": size[1],
                "mode": mode,
            })
            lines.append(("[Pass] %s" % asset_id) if not reasons
                         else "[Reject] %s %s" % (asset_id, " ".join(reasons)))

    for msg in errors:
        if msg.startswith("알 수 없는"):
            lines.append("[Fail] " + msg)
    return records, lines, errors


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="후보 PNG 의 형식, 크기, 색상 모드를 검사한다")
    parser.add_argument("--root", default=".", help="기준 폴더")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    records, lines, errors = check(args.root)
    for line in lines:
        print(line)
    passed = sum(1 for r in records if r["spec_pass"])
    write_json_atomic(os.path.join(args.root, REPORT_PATH), records)
    print("후보 %d / 규격 통과 %d / 규격 탈락 %d" % (len(SCENES) * len(VERSIONS), passed, len(records) - passed))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
