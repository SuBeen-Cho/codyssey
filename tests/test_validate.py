"""패키지 검증 테스트. 사람이 쓰는 칸(점수, 근거, 보고서, 서비스 후보)은 테스트용 가짜 값으로 채운다."""
import json
import os

from PIL import Image

REPORT = """# 품질 보고서 (테스트용)

## 검수 기준
테스트 기준

## 버전 비교
테스트 비교

## 선택 근거
테스트 근거

## 실패 분석

| asset_id | 실패 원인 | 조치 | 수정 후 결과 |
|---|---|---|---|
| scene_02__prompt_v1 | 규격 검사 크기 위반 | 대체 선택. 테스트 | scene_02__prompt_v3 select |
| scene_04__prompt_v1 | 금지 요소 워터마크 | 제외. 테스트 | scene_04__prompt_v3 select |
| scene_05__prompt_v2 | 필수 요소 누락 | 대체 선택. 테스트 | scene_05__prompt_v3 select |

## AI 제안 검증
테스트 검증
"""


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, data):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def complete_package(rev):
    """사람 입력 칸을 테스트용 값으로 채워 제출 가능한 패키지를 만든다."""
    path = os.path.join("reviews", "review_records.json")
    recs = load(path)
    for r in recs:
        r["human_style_scores"] = dict(r["style_scores"])
        r["style_rationale"] = {k: "테스트 근거" for k in r["style_scores"]}
    save(path, recs)
    assert rev.main(["--style-min", "6"]) == 0
    with open(os.path.join("reports", "QUALITY_REPORT.md"), "w", encoding="utf-8") as f:
        f.write(REPORT)
    os.makedirs(os.path.join("fixtures", "service_candidates"), exist_ok=True)
    manifest = []
    for v in ("v1", "v2", "v3"):
        aid = "scene_03__prompt_%s__service" % v
        rel = "fixtures/service_candidates/%s.png" % aid
        Image.new("RGB", (64, 64), (120, 80, 200)).save(rel)
        manifest.append({"asset_id": aid, "scene_id": "scene_03", "prompt_version": v, "filename": rel,
                         "model": "test-model", "seed_or_request_id": "없음", "generated_at": "2026-12-12T00:00:00+09:00",
                         "source": "test", "license": "test terms", "prompt_text": "test"})
    save(os.path.join("fixtures", "service_candidates_manifest.json"), manifest)
    assert rev.main(["--fill-auto", "--service"]) == 0


def test_full_package_passes(ws, rev, val, capsys):
    complete_package(rev)
    assert val.main([]) == 0
    out = capsys.readouterr().out
    assert "[Fail]" not in out
    assert "[Pass] 후보 18 / 최종 6 / 프롬프트 버전 3 / 실패 분석 3" in out


def test_missing_human_scores_fails(ws, rev, val):
    complete_package(rev)
    path = os.path.join("reviews", "review_records.json")
    recs = load(path)
    recs[0]["human_style_scores"]["palette"] = None
    save(path, recs)
    assert val.main([]) == 1


def test_final_not_byte_identical_fails(ws, rev, val, capsys):
    complete_package(rev)
    final = os.path.join("outputs", "final")
    name = sorted(os.listdir(final))[0]
    with Image.open(os.path.join(final, name)) as img:
        img.save(os.path.join(final, name), "PNG", compress_level=1)
    assert val.main([]) == 1
    assert "바이트가 같지 않다" in capsys.readouterr().out


def test_low_final_average_fails(ws, rev, val, capsys):
    complete_package(rev)
    path = os.path.join("reviews", "review_records.json")
    recs = load(path)
    for r in recs:
        if r["prompt_version"] == "v3":
            r["style_scores"] = {"palette": 2, "lighting": 2, "density": 1, "texture": 1}
            r["human_style_scores"] = dict(r["style_scores"])
    save(path, recs)
    assert rev.main(["--style-min", "6"]) == 0
    assert val.main([]) == 1
    assert "평균" in capsys.readouterr().out


def test_report_section_missing_fails(ws, rev, val):
    complete_package(rev)
    with open(os.path.join("reports", "QUALITY_REPORT.md"), "w", encoding="utf-8") as f:
        f.write(REPORT.replace("## AI 제안 검증\n테스트 검증\n", ""))
    assert val.main([]) == 1


def test_failure_analysis_needs_three_causes(ws, rev, val):
    complete_package(rev)
    text = REPORT.replace("금지 요소 워터마크", "규격 검사 크기 위반").replace("필수 요소 누락", "규격 검사 크기 위반")
    with open(os.path.join("reports", "QUALITY_REPORT.md"), "w", encoding="utf-8") as f:
        f.write(text)
    assert val.main([]) == 1


def test_manifest_missing_record_fails(ws, rev, val):
    complete_package(rev)
    path = os.path.join("fixtures", "t01_candidates_manifest.json")
    save(path, load(path)[:-1])
    assert val.main([]) == 1


def test_prompt_with_non_brief_variable_fails(ws, rev, val):
    complete_package(rev)
    with open(os.path.join("prompts", "v2.txt"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join("prompts", "v2.txt"), "w", encoding="utf-8") as f:
        f.write("{mood} " + text)
    assert val.main([]) == 1
