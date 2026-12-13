"""검수와 선별 테스트: 코드 판정, 4개 조건, 동점 규칙, 합격선 재실행, 재생성 종료 코드"""
import json
import os

RECORDS = os.path.join("reviews", "review_records.json")


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(p, data):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def records_by_id():
    return {r["asset_id"]: r for r in load(RECORDS)}


def test_auto_detects_error_samples(ws):
    recs = records_by_id()
    assert recs["scene_04__prompt_v1"]["forbidden_found"] == ["워터마크"]
    assert recs["scene_05__prompt_v2"]["required_met"] == ["빛나는 지도"]
    others = [r for a, r in recs.items() if a not in ("scene_04__prompt_v1", "scene_05__prompt_v2", "scene_02__prompt_v1")]
    assert all(len(r["required_met"]) == 2 and r["forbidden_found"] == [] for r in others)


def test_detection_does_not_use_expected_sample_issue(ws, rev):
    """매니페스트의 정답 칸을 지우거나 파일을 없애도 검출 결과는 같다."""
    os.remove(os.path.join("fixtures", "t01_candidates_manifest.json"))
    os.remove(RECORDS)
    assert rev.main(["--fill-auto"]) == 0
    recs = records_by_id()
    assert recs["scene_04__prompt_v1"]["forbidden_found"] == ["워터마크"]
    assert len(recs["scene_05__prompt_v2"]["required_met"]) == 1


def test_select_with_style_min_6(ws, rev, capsys):
    assert rev.main(["--style-min", "6"]) == 0
    out = capsys.readouterr().out
    assert "후보 18 / 규격 탈락 1 / 금지 요소 탈락 1 / 필수 요소 누락 1" in out
    summary = load(os.path.join("reports", "review_summary.json"))
    assert summary["style_min"] == 6
    selected = [c for c in summary["candidates"] if c["decision"] == "select"]
    assert len(selected) == 6 and {c["scene_id"] for c in selected} == {"scene_%02d" % i for i in range(1, 7)}
    assert sorted(os.listdir(os.path.join("outputs", "final"))) == sorted(c["asset_id"] + ".png" for c in selected)
    assert summary["final_style_average"] >= 7


def test_rerun_style_min_7_uses_records_and_other_location(ws, rev):
    assert rev.main(["--style-min", "6"]) == 0
    before = sorted(os.listdir(os.path.join("outputs", "final")))
    mtime = os.path.getmtime(os.path.join("fixtures", "t01_candidates", "scene_01__prompt_v1.png"))
    code = rev.main(["--style-min", "7", "--output", os.path.join("reports", "review_summary_style7")])
    assert code in (0, 1)
    assert os.path.exists(os.path.join("reports", "review_summary_style7.json"))
    assert os.path.isdir(os.path.join("reports", "review_summary_style7_final"))
    assert sorted(os.listdir(os.path.join("outputs", "final"))) == before  # 기본 최종 폴더는 그대로
    assert os.path.getmtime(os.path.join("fixtures", "t01_candidates", "scene_01__prompt_v1.png")) == mtime


def test_regenerate_exits_nonzero(ws, rev, capsys):
    """합격선 8 이면 7점이 최고인 장면은 재생성 대상이 되어 0이 아닌 코드로 끝난다."""
    recs = load(RECORDS)
    for r in recs:
        if r["scene_id"] == "scene_02":
            r["style_scores"] = {"palette": 2, "lighting": 2, "density": 2, "texture": 1}
    save(RECORDS, recs)
    assert rev.main(["--style-min", "8"]) == 1
    summary = load(os.path.join("reports", "review_summary.json"))
    assert "scene_02" in summary["regenerate_scenes"]
    assert all(c["decision"] == "regenerate" for c in summary["candidates"] if c["scene_id"] == "scene_02")
    assert "[Regenerate]" in capsys.readouterr().out


def test_tie_break_prefers_later_version(ws, rev):
    recs = load(RECORDS)
    for r in recs:
        if r["scene_id"] == "scene_01":
            r["style_scores"] = {"palette": 2, "lighting": 2, "density": 2, "texture": 1}
    save(RECORDS, recs)
    assert rev.main([]) == 0
    summary = load(os.path.join("reports", "review_summary.json"))
    chosen = [c for c in summary["candidates"] if c["scene_id"] == "scene_01" and c["decision"] == "select"]
    assert chosen[0]["asset_id"] == "scene_01__prompt_v3" and "동점" in chosen[0]["reason"]
    tied = [c for c in summary["candidates"] if c["scene_id"] == "scene_01" and c["decision"] == "reject"
            and c["style_score"] == chosen[0]["style_score"]]
    assert tied and all("동점" in c["reason"] and "더 높아" not in c["reason"] for c in tied)


def test_refill_keeps_human_fields(ws, rev):
    recs = load(RECORDS)
    recs[0]["human_style_scores"] = {"palette": 2, "lighting": 0, "density": 1, "texture": 1}
    recs[0]["style_rationale"]["palette"] = "사람이 적은 근거"
    save(RECORDS, recs)
    assert rev.main(["--fill-auto"]) == 0
    again = records_by_id()[recs[0]["asset_id"]]
    assert again["human_style_scores"]["palette"] == 2
    assert again["style_rationale"]["palette"] == "사람이 적은 근거"


def test_human_mode_item_is_not_overwritten(ws, rev):
    recs = load(RECORDS)
    recs[0]["mode"]["style"]["lighting"] = "human"
    recs[0]["style_scores"]["lighting"] = 2
    save(RECORDS, recs)
    assert rev.main(["--fill-auto"]) == 0
    again = records_by_id()[recs[0]["asset_id"]]
    assert again["style_scores"]["lighting"] == 2 and "lighting" not in again["style_metrics"]


def test_missing_records_is_input_error(ws, rev):
    os.remove(RECORDS)
    assert rev.main([]) == 2


def test_style_metrics_ranges(ws):
    for r in load(RECORDS):
        m = r["style_metrics"]
        assert 0 <= m["palette"] <= 1 and 0 <= m["density"] <= 1 and 0 <= m["texture"] <= 1


def test_human_found_forbidden_rejects(ws, rev):
    """사람이 금지 요소를 '있음'(true)으로 확인한 후보는 선택되지 않는다."""
    recs = load(RECORDS)
    for r in recs:
        if r["asset_id"] == "scene_01__prompt_v3":
            r["forbidden_human_checked"] = {k: (k == "사람 얼굴") for k in r["forbidden_human_checked"]}
    save(RECORDS, recs)
    rev.main(["--style-min", "6"])
    summary = load(os.path.join("reports", "review_summary.json"))
    row = next(c for c in summary["candidates"] if c["asset_id"] == "scene_01__prompt_v3")
    assert row["decision"] != "select"
    assert "사람 얼굴" in row["forbidden_found"]


SUMMARY = os.path.join("reports", "review_summary.json")


def _set_human(asset_id, scores):
    recs = load(RECORDS)
    for r in recs:
        if r["asset_id"] == asset_id:
            r["human_style_scores"] = scores
    save(RECORDS, recs)


def _row(asset_id):
    return next(r for r in load(SUMMARY)["candidates"] if r["asset_id"] == asset_id)


def test_human_review_flag_on_big_item_gap_keeps_decision(ws, rev):
    """재질 코드 2, 사람 0 이면 표시가 붙지만 선택 결과는 그대로다."""
    rev.main(["--style-min", "6"])
    before = {r["asset_id"]: r["decision"] for r in load(SUMMARY)["candidates"]}
    code = records_by_id()["scene_01__prompt_v3"]["style_scores"]
    assert code["texture"] == 2
    _set_human("scene_01__prompt_v3", dict(code, texture=0))
    rev.main(["--style-min", "6"])
    row = _row("scene_01__prompt_v3")
    assert row["human_review_flag"] is True
    assert row["score_gap"]["texture"] == 2 and row["score_gap"]["total"] == 2
    assert {r["asset_id"]: r["decision"] for r in load(SUMMARY)["candidates"]} == before
    assert load(SUMMARY)["human_review_rule"] == {"item_gap": 2, "total_gap": 3}


def test_human_review_flag_off_for_small_gaps(ws, rev):
    """항목 차이가 모두 1 이하이고 합계 차이가 2 이면 표시하지 않는다."""
    code = records_by_id()["scene_01__prompt_v3"]["style_scores"]
    human = dict(code)
    human["palette"] = code["palette"] - 1
    human["texture"] = code["texture"] - 1
    _set_human("scene_01__prompt_v3", human)
    rev.main(["--style-min", "6"])
    row = _row("scene_01__prompt_v3")
    assert row["score_gap"]["total"] == 2
    assert row["human_review_flag"] is False


def test_human_review_flag_off_without_human_scores(ws, rev, capsys):
    _set_human("scene_01__prompt_v3", {"palette": None, "lighting": None, "density": None, "texture": None})
    rev.main(["--style-min", "6"])
    row = _row("scene_01__prompt_v3")
    assert row["human_review_flag"] is False
    assert row["score_gap"] is None
    assert "[Review]" in capsys.readouterr().out
