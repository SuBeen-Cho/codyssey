"""규격 검사 테스트: 규격 탈락 사유 3가지와 구조 오류 4가지"""
import json
import os
import shutil

from PIL import Image

FOLDER = os.path.join("fixtures", "t01_candidates")


def spec_records():
    with open(os.path.join("reports", "spec_check.json"), encoding="utf-8") as f:
        return {r["asset_id"]: r for r in json.load(f)}


def path(asset_id, ext="png"):
    return os.path.join(FOLDER, "%s.%s" % (asset_id, ext))


# --- 규격 탈락 사유 3가지 (정상 종료) ---------------------------------------
def test_reject_size(ws, chk):
    assert chk.main([]) == 0
    rec = spec_records()["scene_02__prompt_v1"]
    assert rec["spec_pass"] is False and rec["reasons"] == ["size_mismatch"]
    assert sum(1 for r in spec_records().values() if r["spec_pass"]) == 17


def test_reject_format(ws, chk):
    with Image.open(path("scene_01__prompt_v1")) as img:
        img.convert("RGB").save(path("scene_01__prompt_v1"), "JPEG")  # 이름은 .png, 내용은 JPEG
    assert chk.main([]) == 0
    assert spec_records()["scene_01__prompt_v1"]["reasons"] == ["format_mismatch"]


def test_reject_mode(ws, chk):
    with Image.open(path("scene_03__prompt_v2")) as img:
        img.convert("L").save(path("scene_03__prompt_v2"), "PNG")
    assert chk.main([]) == 0
    assert spec_records()["scene_03__prompt_v2"]["reasons"] == ["mode_mismatch"]


def test_rgba_is_allowed(ws, chk):
    with Image.open(path("scene_03__prompt_v3")) as img:
        img.convert("RGBA").save(path("scene_03__prompt_v3"), "PNG")
    assert chk.main([]) == 0
    assert spec_records()["scene_03__prompt_v3"]["spec_pass"] is True


# --- 구조 오류 4가지 (탈락 사유에 넣지 않고 0이 아닌 종료) ----------------------
def test_missing_file(ws, chk, capsys):
    os.remove(path("scene_06__prompt_v2"))
    assert chk.main([]) == 1
    out = capsys.readouterr().out
    assert "[Fail] 누락 파일 fixtures/t01_candidates/scene_06__prompt_v2.png" in out
    assert "후보 18 / 규격 통과 16 / 규격 탈락 1" in out
    assert "scene_06__prompt_v2" not in spec_records()


def test_duplicate_scene_version(ws, chk, capsys):
    shutil.copyfile(path("scene_01__prompt_v1"), os.path.join(FOLDER, "scene_01__prompt_v1_copy.png"))
    assert chk.main([]) == 1
    assert "장면과 버전 중복" in capsys.readouterr().out
    assert "scene_01__prompt_v1" not in spec_records()


def test_unknown_version(ws, chk, capsys):
    shutil.copyfile(path("scene_01__prompt_v1"), path("scene_01__prompt_v4"))
    assert chk.main([]) == 1
    assert "알 수 없는 버전 v4" in capsys.readouterr().out


def test_truncated_image(ws, chk, capsys):
    p = path("scene_05__prompt_v3")
    with open(p, "rb") as f:
        data = f.read()
    with open(p, "wb") as f:
        f.write(data[: len(data) // 2])
    assert chk.main([]) == 1
    assert "열리지 않거나 잘린 이미지 scene_05__prompt_v3.png" in capsys.readouterr().out
    assert "scene_05__prompt_v3" not in spec_records()


def test_unopenable_file(ws, chk):
    with open(path("scene_04__prompt_v2"), "wb") as f:
        f.write(b"not an image")
    assert chk.main([]) == 1
    assert "scene_04__prompt_v2" not in spec_records()
