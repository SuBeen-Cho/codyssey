"""패키지 검증 명령: 제출 패키지를 검사하고 어긋나면 0이 아닌 종료 코드(1)로 알린다.

실행 예: python scripts/validate_t01_package.py
검사 묶음마다 [Pass] 또는 [Fail] 줄을 출력하고, 모두 통과하면 마지막에 요약 [Pass] 줄을 출력한다.
"""
import argparse
import filecmp
import hashlib
import json
import os
import re
import string
import sys

from PIL import Image

SCENES = ["scene_%02d" % i for i in range(1, 7)]
VERSIONS = ("v1", "v2", "v3")
STYLE_ITEMS = ("palette", "lighting", "density", "texture")
BRIEF_FIELDS = ("scene_id", "purpose", "required_elements", "forbidden_elements", "style_rules")
REPORT_SECTIONS = ("## 검수 기준", "## 버전 비교", "## 선택 근거", "## 실패 분석", "## AI 제안 검증")
ACTIONS = ("대체 선택", "프롬프트 수정 후 재생성", "제외")
FINAL_AVERAGE_MIN = 7.0
LICENSE = "CC0-1.0"
SERVICE_FIELDS = ("asset_id", "scene_id", "prompt_version", "filename", "model", "seed_or_request_id",
                  "generated_at", "source", "license", "prompt_text")


class Check:
    """검사 묶음 하나의 결과를 모은다."""

    def __init__(self, title):
        self.title = title
        self.problems = []

    def fail(self, msg):
        self.problems.append(msg)

    @property
    def ok(self):
        return not self.problems


def load_json(root, rel, check):
    path = os.path.join(root, rel)
    if not os.path.exists(path):
        check.fail("%s 없음" % rel)
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        check.fail("%s JSON 오류: %s" % (rel, exc))
        return None


def read_text(root, rel, check):
    path = os.path.join(root, rel)
    if not os.path.exists(path):
        check.fail("%s 없음" % rel)
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
def check_briefs(root):
    c = Check("브리프 6건 · 장면 ID 고유 · 필드 5개")
    briefs = load_json(root, "fixtures/t01_briefs.json", c)
    if briefs is None:
        return c, None
    if not isinstance(briefs, list) or len(briefs) != 6:
        c.fail("브리프는 6건이어야 한다")
        return c, None
    if not all(isinstance(b, dict) for b in briefs):
        c.fail("브리프 항목은 모두 JSON 객체여야 한다")
        return c, None
    ids = [b.get("scene_id") for b in briefs]
    if sorted(ids, key=str) != SCENES:
        c.fail("장면 ID 가 scene_01~scene_06 과 일대일이 아니다: %s" % ids)
    filled = lambda v: isinstance(v, str) and v.strip() != ""
    for b in briefs:
        sid = b.get("scene_id")
        missing = [k for k in BRIEF_FIELDS if k not in b]
        if missing:
            c.fail("%s 필드 누락: %s" % (sid, ", ".join(missing)))
            continue
        p = b["purpose"] if isinstance(b["purpose"], dict) else {}
        palette = p.get("palette") if isinstance(p.get("palette"), list) else []
        if not filled(p.get("theme")) or len(palette) != 2 or not p.get("center_shape"):
            c.fail("%s 목적(주제, 팔레트 2색, 중심 도형)이 불완전하다" % sid)
        for code in palette:
            if not re.match(r"^#[0-9A-Fa-f]{6}$", str(code)):
                c.fail("%s 팔레트 색 형식 오류: %s" % (sid, code))
        req = b["required_elements"] if isinstance(b["required_elements"], list) else []
        if len(req) != 2 or not all(isinstance(r, dict) and filled(r.get("name")) for r in req):
            c.fail("%s 필수 요소는 이름이 있는 2개여야 한다" % sid)
        forb = b["forbidden_elements"] if isinstance(b["forbidden_elements"], list) else []
        if len(forb) != 2 or not all(filled(f) for f in forb):
            c.fail("%s 금지 요소는 비어 있지 않은 2개여야 한다" % sid)
        rules = b["style_rules"] if isinstance(b["style_rules"], dict) else {}
        if sorted(rules) != sorted(STYLE_ITEMS):
            c.fail("%s 스타일 규칙은 %s 4개여야 한다" % (sid, ", ".join(STYLE_ITEMS)))
    return c, briefs


def check_prompts(root, briefs):
    c = Check("프롬프트 3개 버전 · 브리프 변수만 사용 · CHANGES.md")
    formatter = string.Formatter()
    for v in VERSIONS:
        text = read_text(root, "prompts/%s.txt" % v, c)
        if text is None:
            continue
        lines = text.splitlines()
        marks = [i for i, line in enumerate(lines) if line.strip() == "[render]"]
        if not marks:
            c.fail("prompts/%s.txt 에 [render] 줄이 없다" % v)
        sentence = "\n".join(lines[:marks[-1]] if marks else lines)
        try:
            fields = [f for _, f, _, _ in formatter.parse(sentence) if f is not None]
        except ValueError as exc:
            c.fail("prompts/%s.txt 의 중괄호 변수 형식이 잘못되었다: %s" % (v, exc))
            continue
        if not fields:
            c.fail("prompts/%s.txt 에 브리프 변수가 없다" % v)
        for f in fields:
            root_key = re.split(r"[.\[]", f, maxsplit=1)[0]
            if root_key not in BRIEF_FIELDS:
                c.fail("prompts/%s.txt 의 변수 {%s} 는 브리프 항목이 아니다" % (v, f))
        if briefs and not c.problems:
            for b in briefs:
                try:
                    sentence.format(**b)
                except (KeyError, IndexError, AttributeError, TypeError, ValueError) as exc:
                    c.fail("prompts/%s.txt 를 %s 브리프로 채울 수 없다: %r" % (v, b.get("scene_id"), exc))
    changes = read_text(root, "prompts/CHANGES.md", c)
    if changes is not None:
        for v in VERSIONS:
            if v not in changes:
                c.fail("CHANGES.md 에 %s 기록이 없다" % v)
    return c


def check_candidates(root):
    c = Check("후보 18개 · 매니페스트 18건 일대일 · 출처와 라이선스")
    manifest = load_json(root, "fixtures/t01_candidates_manifest.json", c)
    folder = os.path.join(root, "fixtures", "t01_candidates")
    files = sorted(n for n in os.listdir(folder) if n.endswith(".png")) if os.path.isdir(folder) else []
    expected = ["%s__prompt_%s.png" % (s, v) for s in SCENES for v in VERSIONS]
    if files != expected:
        c.fail("후보 PNG 가 정확히 18개가 아니다 (누락 %s, 추가 %s)" % (
            sorted(set(expected) - set(files)), sorted(set(files) - set(expected))))
    if manifest is None:
        return c
    ids = [m.get("asset_id") for m in manifest]
    if sorted(ids) != sorted(n[:-4] for n in expected) or len(ids) != len(set(ids)):
        c.fail("매니페스트 asset_id 가 후보 18개와 일대일이 아니다")
    for m in manifest:
        aid = m.get("asset_id")
        for key in ("scene_id", "seed_or_request_id", "source", "license", "filename", "model", "generated_at"):
            if not m.get(key):
                c.fail("%s 매니페스트에 %s 가 없다" % (aid, key))
        if "expected_sample_issue" not in m:
            c.fail("%s 매니페스트에 expected_sample_issue 필드가 없다" % aid)
        if m.get("license") != LICENSE:
            c.fail("%s 라이선스가 %s 가 아니다" % (aid, LICENSE))
        if m.get("status", "ok") != "ok":
            c.fail("%s 생성 실패 기록(status=%s)" % (aid, m.get("status")))
        path = os.path.join(root, m.get("filename", ""))
        if m.get("filename") and not os.path.exists(path):
            c.fail("%s 파일 없음: %s" % (aid, m.get("filename")))
        elif m.get("sha256") and sha256_file(path) != m["sha256"]:
            c.fail("%s 파일 sha256 이 매니페스트와 다르다" % aid)
    issues = [m for m in manifest if m.get("expected_sample_issue")]
    if len(issues) != 3:
        c.fail("오류 설명이 있는 공개 오류 샘플은 3건이어야 한다 (현재 %d건)" % len(issues))
    return c


def check_records(root):
    c = Check("검수 기록 18건 · 판정 방식 구분 · 사람 점수와 근거")
    records = load_json(root, "reviews/review_records.json", c)
    if records is None:
        return c, {}
    by_id = {r.get("asset_id"): r for r in records}
    for s in SCENES:
        for v in VERSIONS:
            aid = "%s__prompt_%s" % (s, v)
            r = by_id.get(aid)
            if r is None:
                c.fail("%s 검수 기록 없음" % aid)
                continue
            mode = r.get("mode", {}).get("style", {})
            auto_items = [k for k in STYLE_ITEMS if mode.get(k) == "auto"]
            human = r.get("human_style_scores") or {}
            rationale = r.get("style_rationale") or {}
            for k in STYLE_ITEMS:
                if r.get("style_scores", {}).get(k) not in (0, 1, 2):
                    c.fail("%s %s 점수가 0~2 가 아니다" % (aid, k))
                if not str(rationale.get(k, "")).strip():
                    c.fail("%s %s 근거 문장이 비어 있다" % (aid, k))
            for k in auto_items:
                if k not in r.get("style_metrics", {}):
                    c.fail("%s 코드 판정 항목 %s 의 지표 값이 없다" % (aid, k))
                if human.get(k) not in (0, 1, 2):
                    c.fail("%s 코드 판정 항목 %s 의 사람 점수(human_style_scores)가 없다" % (aid, k))
    if not any(r.get("mode", {}).get("style", {}).get(k) == "auto" for r in records for k in STYLE_ITEMS):
        c.fail("코드가 판정한 스타일 항목이 1개 이상 있어야 한다")
    return c, by_id


def check_finals(root, style_min, records):
    c = Check("최종 6개 · 장면마다 하나 · 바이트 동일 · 규격 · 필수 100% · 금지 0 · 스타일")
    summary = load_json(root, "reports/review_summary.json", c)
    spec = load_json(root, "reports/spec_check.json", c)
    final_dir = os.path.join(root, "outputs", "final")
    finals = sorted(n for n in os.listdir(final_dir) if n.endswith(".png")) if os.path.isdir(final_dir) else []
    if len(finals) != 6:
        c.fail("outputs/final 의 PNG 가 6개가 아니다 (%d개)" % len(finals))
    scenes = [n.split("__")[0] for n in finals]
    if sorted(scenes) != SCENES:
        c.fail("최종 이미지가 장면마다 하나가 아니다: %s" % scenes)
    spec_by_id = {r["asset_id"]: r for r in (spec or [])}
    selected = {}
    if summary:
        selected = {r["asset_id"]: r for r in summary.get("candidates", []) if r.get("decision") == "select"}
        if sorted(a + ".png" for a in selected) != finals:
            c.fail("review_summary.json 의 선택(select)과 outputs/final 파일이 다르다")
    totals = []
    for name in finals:
        aid = name[:-4]
        src = os.path.join(root, "fixtures", "t01_candidates", name)
        if not os.path.exists(src) or not filecmp.cmp(src, os.path.join(final_dir, name), shallow=False):
            c.fail("%s 가 후보 파일과 바이트가 같지 않다" % name)
        try:
            with Image.open(os.path.join(final_dir, name)) as img:
                if img.format != "PNG" or img.size != (1024, 1024) or img.mode not in ("RGB", "RGBA"):
                    c.fail("%s 규격 불일치 (%s %s %s)" % (name, img.format, img.size, img.mode))
        except Exception as exc:
            c.fail("%s 를 열 수 없다: %s" % (name, type(exc).__name__))
        if not spec_by_id.get(aid, {}).get("spec_pass"):
            c.fail("%s 규격 검사 통과 기록이 없다" % aid)
        rec = records.get(aid)
        if rec is None:
            c.fail("%s 검수 기록 없음" % aid)
            continue
        if len(rec.get("required_met", [])) != rec.get("required_total", 2):
            c.fail("%s 필수 요소 100%% 미충족" % aid)
        human_seen = [k for k, v in (rec.get("forbidden_human_checked") or {}).items() if v is True]
        if rec.get("forbidden_found") or human_seen:
            c.fail("%s 금지 요소 발견: %s" % (aid, list(rec.get("forbidden_found") or []) + human_seen))
        scores = rec.get("style_scores", {})
        if any(scores.get(k) not in (0, 1, 2) for k in STYLE_ITEMS):
            c.fail("%s 스타일 점수가 불완전하다" % aid)
            continue
        total = sum(scores[k] for k in STYLE_ITEMS)
        totals.append(total)
        if total < style_min:
            c.fail("%s 스타일 합계 %d점이 합격선 %d점 미만" % (aid, total, style_min))
        if aid in selected and selected[aid].get("style_score") != total:
            c.fail("%s 요약의 style_score 가 검수 기록 합계와 다르다" % aid)
    if totals and sum(totals) / float(len(totals)) < FINAL_AVERAGE_MIN:
        c.fail("최종 6개 스타일 평균 %.2f점이 %.0f점 미만" % (sum(totals) / float(len(totals)), FINAL_AVERAGE_MIN))
    c.average = sum(totals) / float(len(totals)) if totals else None
    return c


def parse_failure_table(text):
    """'## 실패 분석' 절의 표에서 데이터 행을 읽는다."""
    m = re.search(r"^## 실패 분석\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        return []
    rows = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [x.strip() for x in line.strip("|").split("|")]
        if all(re.match(r"^:?-{3,}:?$", x) for x in cells if x):
            continue
        if cells and cells[0] in ("asset_id", "후보 ID"):
            continue
        rows.append(cells)
    return rows


def check_report(root):
    c = Check("품질 보고서 다섯 절 · 실패 분석 3건 · 원인 3종")
    text = read_text(root, "reports/QUALITY_REPORT.md", c)
    c.failure_rows = 0
    if text is None:
        return c
    for sec in REPORT_SECTIONS:
        m = re.search(r"^%s\s*$(.*?)(?=^## |\Z)" % re.escape(sec), text, re.M | re.S)
        if not m:
            c.fail("'%s' 절이 없다" % sec)
        elif not re.sub(r"<[^>]*>|\s", "", m.group(1)):
            c.fail("'%s' 절이 비어 있다" % sec)
    rows = parse_failure_table(text)
    c.failure_rows = len(rows)
    if len(rows) < 3:
        c.fail("실패 분석 표의 행이 3건 미만이다 (%d건)" % len(rows))
    causes = {r[1] for r in rows if len(r) > 1 and r[1]}
    if len(causes) < 3:
        c.fail("실패 원인이 서로 다른 행이 3종 미만이다")
    for r in rows:
        if len(r) < 4:
            c.fail("실패 분석 행의 칸이 4개가 아니다: %s" % r)
        elif not any(r[2].startswith(a) for a in ACTIONS):
            c.fail("%s 조치가 %s 가운데 하나로 시작하지 않는다" % (r[0], "/".join(ACTIONS)))
    return c


def check_service(root):
    c = Check("서비스 후보 3개 이상 · 매니페스트 · 검수 기록")
    manifest = load_json(root, "fixtures/service_candidates_manifest.json", c)
    records = load_json(root, "reviews/service_review_records.json", c)
    if manifest is None:
        return c
    if len(manifest) < 3:
        c.fail("서비스 후보가 3개 미만이다 (%d개)" % len(manifest))
    for m in manifest:
        missing = [k for k in SERVICE_FIELDS if not m.get(k)]
        if missing:
            c.fail("%s 서비스 매니페스트 필드 누락: %s" % (m.get("asset_id"), ", ".join(missing)))
        if m.get("filename") and not os.path.exists(os.path.join(root, m["filename"])):
            c.fail("%s 파일 없음: %s" % (m.get("asset_id"), m.get("filename")))
    if records is not None:
        ids = {r.get("asset_id") for r in records}
        for m in manifest:
            if m.get("asset_id") not in ids:
                c.fail("%s 서비스 검수 기록 없음" % m.get("asset_id"))
        for r in records:
            for key in ("file_format", "width", "height", "color_mode"):
                if r.get(key) in (None, ""):
                    c.fail("%s 서비스 검수 기록에 %s 가 없다" % (r.get("asset_id"), key))
    return c


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="제출 패키지를 검사한다")
    parser.add_argument("--root", default=".", help="기준 폴더")
    parser.add_argument("--style-min", type=int, default=6, help="최종 후보 한 건의 스타일 합격선")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    root = args.root
    brief_check, briefs = check_briefs(root)
    record_check, records = check_records(root)
    final_check = check_finals(root, args.style_min, records)
    report_check = check_report(root)
    checks = [brief_check, check_prompts(root, briefs), check_candidates(root), record_check,
              final_check, report_check, check_service(root)]
    for c in checks:
        print("[%s] %s" % ("Pass" if c.ok else "Fail", c.title))
        for p in c.problems[:10]:
            print("    - %s" % p)
        if len(c.problems) > 10:
            print("    - ... 외 %d건" % (len(c.problems) - 10))
    if all(c.ok for c in checks):
        print("[Pass] 후보 18 / 최종 6 / 프롬프트 버전 3 / 실패 분석 %d" % report_check.failure_rows)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
