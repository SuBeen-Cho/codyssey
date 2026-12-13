"""생성 명령 테스트: seed 식, 결정성, 공개 오류 샘플, 렌더 지시, 생성 실패 처리"""
import hashlib
import json
import os

from PIL import Image


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def manifest(root):
    with open(os.path.join(root, "fixtures", "t01_candidates_manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def test_seed_formula(gen):
    assert gen.compute_seed(4100, 4, 1) == 4141
    assert gen.compute_seed(4100, 1, 1) == 4111
    assert gen.compute_seed(5000, 6, 3) == 5063


def test_generates_18_with_manifest(ws):
    files = sorted(os.listdir(os.path.join(ws, "fixtures", "t01_candidates")))
    assert len([f for f in files if f.endswith(".png")]) == 18
    records = manifest(ws)
    assert len(records) == 18
    by_id = {r["asset_id"]: r for r in records}
    assert by_id["scene_04__prompt_v1"]["seed_or_request_id"] == "4141"
    assert all(r["license"] == "CC0-1.0" and r["source"] and r["model"] for r in records)


def test_same_command_same_png(inputs_only, gen):
    """같은 환경에서 같은 명령은 같은 후보 PNG 를 만든다 (파일 sha256 비교)."""
    assert gen.main(["--root", "run1"]) == 0
    assert gen.main(["--root", "run2"]) == 0
    folder = os.path.join("fixtures", "t01_candidates")
    for name in sorted(os.listdir(os.path.join("run1", folder))):
        assert sha(os.path.join("run1", folder, name)) == sha(os.path.join("run2", folder, name)), name


def test_seed_base_changes_images(inputs_only, gen):
    assert gen.main(["--root", "a"]) == 0
    assert gen.main(["--root", "b", "--seed-base", "5000"]) == 0
    p = os.path.join("fixtures", "t01_candidates", "scene_01__prompt_v1.png")
    assert sha(os.path.join("a", p)) != sha(os.path.join("b", p))
    assert manifest("b")[0]["seed_or_request_id"] == "5011"


def test_public_error_samples(ws):
    folder = os.path.join(ws, "fixtures", "t01_candidates")
    with Image.open(os.path.join(folder, "scene_02__prompt_v1.png")) as img:
        assert img.size == (768, 1024)
    with Image.open(os.path.join(folder, "scene_01__prompt_v1.png")) as img:
        assert img.size == (1024, 1024) and img.mode == "RGB"
    issues = {r["asset_id"]: r["expected_sample_issue"] for r in manifest(ws)}
    assert {k for k, v in issues.items() if v} == {"scene_02__prompt_v1", "scene_04__prompt_v1", "scene_05__prompt_v2"}


def test_render_parse(gen):
    text = "문장\n[render]\ncontrast=1.2\noutline_px=4\nlight=top_left\ngrain=paper\nnoise_count=3000\n"
    assert gen.parse_render(text) == {"contrast": 1.2, "outline_px": 4, "light": "top_left",
                                      "grain": "paper", "noise_count": 3000}
    assert gen.parse_render("render 없음") == {}
    assert gen.prompt_sentence(text) == "문장"


def test_render_changes_image(inputs_only, gen):
    """렌더 지시만 바꿔도 생성기 코드를 고치지 않고 그림이 달라진다."""
    assert gen.main(["--root", "a"]) == 0
    with open(os.path.join("prompts", "v1.txt"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join("prompts", "v1.txt"), "w", encoding="utf-8") as f:
        f.write(text.replace("light=none", "light=top_left"))
    assert gen.main(["--root", "b"]) == 0
    p = os.path.join("fixtures", "t01_candidates", "scene_01__prompt_v1.png")
    assert sha(os.path.join("a", p)) != sha(os.path.join("b", p))


def test_bad_render_key_is_input_error(inputs_only, gen):
    with open(os.path.join("prompts", "v2.txt"), "a", encoding="utf-8") as f:
        f.write("sparkle=yes\n")
    assert gen.main(["--root", "."]) == 2


def test_bad_render_value_is_input_error(inputs_only, gen):
    with open(os.path.join("prompts", "v3.txt"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join("prompts", "v3.txt"), "w", encoding="utf-8") as f:
        f.write(text.replace("light=top_left", "light=bottom"))
    assert gen.main(["--root", "."]) == 2


def test_mock_fail_continues_and_exits_nonzero(inputs_only, gen, monkeypatch, capsys):
    """MOCK_FAIL_AT 으로 지정한 후보는 failed 로 기록하고 나머지를 이어서 만든 뒤 0이 아닌 코드로 끝난다."""
    monkeypatch.setenv("MOCK_FAIL_AT", "scene_03:v2")
    assert gen.main(["--root", "."]) == 1
    records = {r["asset_id"]: r for r in manifest(".")}
    assert records["scene_03__prompt_v2"]["status"] == "failed"
    assert sum(1 for r in records.values() if r["status"] == "ok") == 17
    assert not os.path.exists(os.path.join("fixtures", "t01_candidates", "scene_03__prompt_v2.png"))
    assert os.path.exists(os.path.join("fixtures", "t01_candidates", "scene_06__prompt_v3.png"))
    assert "[Failed] scene_03__prompt_v2" in capsys.readouterr().out


def test_missing_brief_is_input_error(inputs_only, gen):
    os.remove(os.path.join("fixtures", "t01_briefs.json"))
    assert gen.main(["--root", "."]) == 2


def test_bad_brief_values_are_input_errors(inputs_only, gen):
    """잘못된 색 코드, 빈 주제, 이름 없는 필수 요소는 예외 대신 입력 오류(2)로 끝난다."""
    path = os.path.join("fixtures", "t01_briefs.json")
    with open(path, encoding="utf-8") as f:
        original = json.load(f)
    breakers = [
        lambda b: b[0]["purpose"]["palette"].__setitem__(0, "#GGGGGG"),
        lambda b: b[0]["purpose"].__setitem__("theme", ""),
        lambda b: b[4]["required_elements"][0].pop("name"),
        lambda b: b.__setitem__(1, "not an object"),
    ]
    for breaker in breakers:
        briefs = json.loads(json.dumps(original))
        breaker(briefs)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(briefs, f, ensure_ascii=False)
        assert gen.main(["--root", "."]) == 2
