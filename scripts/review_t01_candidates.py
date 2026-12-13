"""검수와 선별 명령.

1) 검수 기록 채우기:  python scripts/review_t01_candidates.py --fill-auto
   - 후보 18건의 이미지에서 코드 판정 항목(필수 요소 아이콘, 글자/워터마크, 스타일 지표)을 계산해
     reviews/review_records.json 에 쓴다. 사람이 적은 칸(human_style_scores, style_rationale,
     mode 가 human 인 항목의 점수)은 그대로 둔다.
   - --service 를 붙이면 서비스 후보(fixtures/service_candidates_manifest.json)의 형식, 크기,
     색상 모드와 팔레트 지표를 reviews/service_review_records.json 에 채운다.
2) 판정과 선별:  python scripts/review_t01_candidates.py --style-min 6
   - 후보마다 4개 조건(규격 OK, 필수 요소 모두 있음, 금지 요소 없음, 스타일 합계가 합격선 이상)을 보고
     장면마다 1개를 outputs/final/<asset_id>.png 로 복사한다.
   - 충족 후보가 없는 장면이 있으면 재생성 대상으로 표시하고 종료 코드 1 로 끝낸다.
   - 합격선만 바꿔 다시 돌릴 때는 이미지를 새로 만들지 않고, 이미 적힌 검수 기록만으로 다시 판정한다.
     (예: --style-min 7 --output reports/review_summary_style7.json)

이 명령은 자산 매니페스트의 expected_sample_issue 를 읽지 않는다.
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
from collections import deque

from PIL import Image, ImageChops, ImageFilter

SCENES = ["scene_%02d" % i for i in range(1, 7)]
VERSIONS = ("v1", "v2", "v3")
STYLE_ITEMS = ("palette", "lighting", "density", "texture")
BRIEFS_PATH = os.path.join("fixtures", "t01_briefs.json")
CANDIDATE_DIR = os.path.join("fixtures", "t01_candidates")
SPEC_PATH = os.path.join("reports", "spec_check.json")
RECORDS_PATH = os.path.join("reviews", "review_records.json")
SERVICE_MANIFEST_PATH = os.path.join("fixtures", "service_candidates_manifest.json")
SERVICE_RECORDS_PATH = os.path.join("reviews", "service_review_records.json")
DEFAULT_SUMMARY = os.path.join("reports", "review_summary.json")
DEFAULT_FINAL_DIR = os.path.join("outputs", "final")

# ---------------------------------------------------------------------------
# 점수 경계 (초안). 기준을 바꾸면 QUALITY_REPORT.md 의 '## 검수 기준' 에 이전 값과 사유를 남긴다.
# 각 항목: (1점 하한, 2점 하한). 지표가 1점 하한보다 작으면 0점.
# ---------------------------------------------------------------------------
THRESHOLDS = {
    "palette": (0.30, 0.60),   # 브리프 두 색과 ΔE76 < 20 인 픽셀 비율 (60-30-10 규칙)
    "lighting": (2.0, 3.0),    # 왼쪽 위 모서리 칸 L* 중앙값 - 오른쪽 위 모서리 칸 L* 중앙값 (칸 = 가로세로 1/3)
    "density": None,           # 엣지 밀도는 대역으로 판정 (DENSITY_BANDS)
    "texture": (0.50, 0.80),   # 잔 질감이 있는 32x32 칸의 비율 (화면 전체에 고르게 퍼졌는지)
}
DELTA_E_LIMIT = 20.0
# 엣지 픽셀 비율: 2점 대역, 1점 대역(바깥은 0점). 너무 비었거나 너무 복잡하면 감점
DENSITY_BANDS = {"two": (0.010, 0.040), "one": (0.005, 0.080)}
TIE_BREAK = ("v3", "v2", "v1")  # 동점이면 앞에 있는 버전을 고른다
# 사람 재검토 표시: 선택은 바꾸지 않고, 코드 점수와 사람 점수가 크게 다른 후보에 표시만 단다
HUMAN_GAP_ITEM = 2   # 한 항목의 |코드 - 사람| 이 이 값 이상이면 표시
HUMAN_GAP_TOTAL = 3  # 비교한 항목 합계의 |코드 - 사람| 이 이 값 이상이면 표시

# 아이콘·글자 검출 설정 (원본을 절반으로 줄인 이미지 기준)
ICON_COLOR_TOLS = (72, 100, 130)  # 아이콘 색과 RGB 채널 최대 차이 허용치 (좁은 것부터)
ICON_BOX = (44, 72)          # 아이콘 덩어리 한 변 길이 범위(px, 512 기준. 원본 120px 은 60px)
TEXT_MIN_H, TEXT_MAX_H = 12, 80
TEXT_LONG_ROW = 5  # 아이콘과 겹쳐도 글자로 인정하는 줄 길이


# ---------------------------------------------------------------------------
# 공통
# ---------------------------------------------------------------------------
class InputError(Exception):
    pass


def read_json(path, what):
    if not os.path.exists(path):
        raise InputError("%s 이(가) 없다: %s" % (what, path))
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as exc:
            raise InputError("%s JSON 을 읽을 수 없다: %s" % (what, exc))


def load_briefs(path=BRIEFS_PATH):
    """검수에 쓰는 브리프 필드(장면 ID, 팔레트 2색, 필수 요소 이름·아이콘, 금지 요소)를 확인해 장면별 dict 로 돌려준다."""
    briefs = read_json(path, "브리프")
    if not isinstance(briefs, list):
        raise InputError("브리프는 JSON 배열이어야 한다: %s" % path)
    out = {}
    for i, b in enumerate(briefs, start=1):
        try:
            sid = b["scene_id"]
            palette = b["purpose"]["palette"]
            ok = (isinstance(palette, list) and len(palette) == 2
                  and all(isinstance(c, str) and re.match(r"^#[0-9A-Fa-f]{6}$", c) for c in palette)
                  and all(isinstance(r, dict) and str(r.get("name", "")).strip() and r.get("icon")
                          for r in b["required_elements"])
                  and isinstance(b["forbidden_elements"], list))
        except (TypeError, KeyError):
            ok = False
        if not ok:
            raise InputError("%d번째 브리프의 형식이 잘못되었다 (scene_id, purpose.palette 2색, "
                             "required_elements 의 name·icon, forbidden_elements 확인)" % i)
        out[sid] = b
    return out


def write_json_atomic(path, data):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def pixel_list(img):
    """픽셀 값 목록. Pillow 12+ 의 get_flattened_data 가 있으면 쓰고, 없으면 getdata 를 쓴다."""
    getter = getattr(img, "get_flattened_data", None) or img.getdata
    return list(getter())


def hex_to_rgb(code):
    code = code.lstrip("#")
    return tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))


def icon_color_for(palette_top):
    """생성 규칙과 같은 방식으로 배경 위쪽 색에서 아이콘 색(밝은 색/어두운 색)을 정한다."""
    r, g, b = palette_top
    return (24, 24, 24) if (0.299 * r + 0.587 * g + 0.114 * b) >= 128 else (240, 240, 240)


# ---------------------------------------------------------------------------
# 색 변환 (sRGB -> CIELAB, D65)
# ---------------------------------------------------------------------------
def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb_to_lab(rgb):
    r, g, b = (_lin(float(v)) for v in rgb[:3])
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1.0 / 3) if t > 0.008856 else 7.787 * t + 16.0 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e(a, b):
    return math.sqrt(sum((p - q) ** 2 for p, q in zip(a, b)))


# ---------------------------------------------------------------------------
# 스타일 지표
# ---------------------------------------------------------------------------
def palette_ratio(img, palette):
    """브리프 두 색 가운데 하나와 ΔE76 < 20 인 픽셀의 비율 (128x128 로 줄여 계산)."""
    small = img.convert("RGB").resize((128, 128), Image.BOX)
    targets = [srgb_to_lab(hex_to_rgb(c)) for c in palette]
    cache = {}
    hit = 0
    pixels = list(pixel_list(small))
    for px in pixels:
        if px not in cache:
            lab = srgb_to_lab(px)
            cache[px] = min(delta_e(lab, t) for t in targets) < DELTA_E_LIMIT
        hit += cache[px]
    return hit / len(pixels)


def lighting_delta(img):
    """왼쪽 위 모서리 칸과 오른쪽 위 모서리 칸(가로세로 1/3)의 L* 중앙값 차이.
    프롬프트 v3가 왼쪽 위 조명을 지시하므로 그 방향으로 판정한다. 가운데 중심 도형의 영향을 피하려고
    모서리 칸만 보고, 위에서 아래로 바뀌는 배경 그라데이션의 영향을 피하려고 같은 높이끼리 비교한다."""
    small = img.convert("RGB").resize((128, 128), Image.BOX)
    w, h = small.size
    c = w // 3

    def median_l(box):
        vals = sorted(srgb_to_lab(px)[0] for px in pixel_list(small.crop(box)))
        return vals[len(vals) // 2]

    return median_l((0, 0, c, c)) - median_l((w - c, 0, w, c))


def edge_density(img):
    """256x256 로 줄인 회색조에서 엣지 필터 값이 24 를 넘는 픽셀 비율 (작은 질감은 줄이면서 지워진다)."""
    gray = img.convert("L").resize((256, 256), Image.BOX)
    edges = gray.filter(ImageFilter.FIND_EDGES).crop((1, 1, 255, 255))
    hist = edges.histogram()
    return sum(hist[25:]) / float(sum(hist))


def texture_coverage(img, tile=32, pixel_thresh=4, min_hits=3):
    """잔 질감이 화면 전체에 고르게 퍼졌는지: 32x32 칸 가운데 질감 픽셀이 3개 이상인 칸의 비율.
    질감 픽셀은 원본 회색조와 흐리게 한 회색조의 차이가 4 를 넘는 픽셀이다."""
    gray = img.convert("L")
    diff = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(1.0)))
    binary = diff.point(lambda v: 255 if v > pixel_thresh else 0)
    w, h = binary.size
    # 칸 하나의 평균을 구하면 (질감 픽셀 수 / 칸 넓이) * 255 가 된다
    cells = binary.resize((w // tile, h // tile), Image.BOX)
    need = min_hits * 255.0 / (tile * tile)
    data = pixel_list(cells)
    return sum(1 for v in data if v >= need) / float(len(data))


def score_by_threshold(value, bounds):
    low, high = bounds
    return 2 if value >= high else (1 if value >= low else 0)


def score_density(value):
    lo2, hi2 = DENSITY_BANDS["two"]
    lo1, hi1 = DENSITY_BANDS["one"]
    if lo2 <= value <= hi2:
        return 2
    if lo1 <= value <= hi1:
        return 1
    return 0


def style_metrics(img, palette):
    return {
        "palette": round(palette_ratio(img, palette), 4),
        "lighting": round(lighting_delta(img), 3),
        "density": round(edge_density(img), 4),
        "texture": round(texture_coverage(img), 4),
    }


def style_scores_from_metrics(metrics):
    return {
        "palette": score_by_threshold(metrics["palette"], THRESHOLDS["palette"]),
        "lighting": score_by_threshold(metrics["lighting"], THRESHOLDS["lighting"]),
        "density": score_density(metrics["density"]),
        "texture": score_by_threshold(metrics["texture"], THRESHOLDS["texture"]),
    }


# ---------------------------------------------------------------------------
# 덩어리(연결 요소) 분석: 아이콘과 글자 검출
# ---------------------------------------------------------------------------
def components(mask, w, h, min_pixels=6):
    """mask(0/1 리스트)의 4-이웃 연결 요소를 찾아 bbox, 픽셀 수를 돌려준다."""
    seen = bytearray(len(mask))
    found = []
    for start, on in enumerate(mask):
        if not on or seen[start]:
            continue
        seen[start] = 1
        queue = deque([start])
        n, x0, y0, x1, y1 = 0, w, h, -1, -1
        while queue:
            p = queue.popleft()
            n += 1
            y, x = divmod(p, w)
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            for q in (p - 1 if x > 0 else -1, p + 1 if x < w - 1 else -1, p - w, p + w):
                if 0 <= q < len(mask) and mask[q] and not seen[q]:
                    seen[q] = 1
                    queue.append(q)
        if n >= min_pixels:
            bw, bh = x1 - x0 + 1, y1 - y0 + 1
            found.append({"bbox": (x0, y0, x1, y1), "w": bw, "h": bh, "pixels": n, "fill": n / float(bw * bh)})
    return found


def classify_icon(comp):
    """채움 비율로 아이콘 모양을 정한다: 사각형 1.0, 원 0.785, 삼각형 0.5."""
    lo, hi = ICON_BOX
    if not (lo <= comp["w"] <= hi and lo <= comp["h"] <= hi):
        return None
    if abs(comp["w"] - comp["h"]) > 0.25 * max(comp["w"], comp["h"]):
        return None
    f = comp["fill"]
    if f >= 0.88:
        return "square"
    if f >= 0.66:
        return "circle"
    if 0.36 <= f <= 0.62:
        return "triangle"
    return None


def clean_mask(mask, w, h):
    """마스크의 작은 잡음을 정리한다: 닫기(점이 뚫은 구멍 메우기) 다음 열기(붙은 점과 가는 다리 끊기)."""
    img = Image.new("L", (w, h))
    img.putdata([255 if v else 0 for v in mask])
    img = img.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    img = img.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    return [1 if v >= 128 else 0 for v in pixel_list(img)]


def corner_fill(comp, mask, w):
    """덩어리 bbox 네 모서리(한 변의 20%) 칸의 채움 비율: (왼위, 오위, 왼아래, 오아래)."""
    x0, y0, x1, y1 = comp["bbox"]
    k = max(2, int(0.2 * min(comp["w"], comp["h"])))
    out = []
    for cx, cy in ((x0, y0), (x1 - k + 1, y0), (x0, y1 - k + 1), (x1 - k + 1, y1 - k + 1)):
        n = sum(mask[(cy + dy) * w + cx + dx] for dy in range(k) for dx in range(k))
        out.append(n / float(k * k))
    return out


def classify_icon_shape(comp, mask, w):
    """크기·비율이 아이콘이면 모서리 채움과 채움 비율로 사각형/원/삼각형을 정한다.
    사각형은 네 모서리가 모두 차 있고, 삼각형은 아래 두 모서리만, 원은 네 모서리가 모두 비어 있다."""
    lo, hi = ICON_BOX
    if not (lo <= comp["w"] <= hi and lo <= comp["h"] <= hi):
        return None
    if abs(comp["w"] - comp["h"]) > 0.25 * max(comp["w"], comp["h"]):
        return None
    tl, tr, bl, br = corner_fill(comp, mask, w)
    f = comp["fill"]
    if min(tl, tr, bl, br) >= 0.5 and f >= 0.75:
        return "square"
    if max(tl, tr) < 0.3 and min(bl, br) >= 0.35 and 0.3 <= f <= 0.68:
        return "triangle"
    if max(tl, tr, bl, br) < 0.5 and 0.6 <= f <= 0.92:
        return "circle"
    return None


def detect_icons(img, palette):
    """아이콘 색에 가까운 픽셀 덩어리 가운데 아이콘 크기인 것을 모양별로 센다.
    대비 효과나 조명으로 아이콘 색이 바뀔 수 있어, 색 허용치를 ICON_COLOR_TOLS 순서로 넓혀 보며
    아이콘이 가장 많이 잡힌 결과를 쓴다(같으면 좁은 허용치)."""
    small = img.convert("RGB").resize((img.size[0] // 2, img.size[1] // 2), Image.BOX)
    w, h = small.size
    target = icon_color_for(hex_to_rgb(palette[0]))
    dist = [max(abs(p[0] - target[0]), abs(p[1] - target[1]), abs(p[2] - target[2])) for p in pixel_list(small)]
    best = []
    for tol in ICON_COLOR_TOLS:
        mask = clean_mask([1 if d <= tol else 0 for d in dist], w, h)
        shapes = []
        for comp in components(mask, w, h, min_pixels=200):
            kind = classify_icon_shape(comp, mask, w)
            if kind:
                shapes.append({"shape": kind, "bbox": comp["bbox"], "fill": round(comp["fill"], 3), "tol": tol})
        if len(shapes) > len(best):
            best = shapes
    return best


def inside_any(bbox, boxes, margin=8):
    """덩어리 상자(bbox)가 아이콘 상자(boxes) 가운데 하나에 여유(margin)를 두고 들어가는지 확인하는 함수."""
    return any(bbox[0] >= b[0] - margin and bbox[1] >= b[1] - margin
               and bbox[2] <= b[2] + margin and bbox[3] <= b[3] + margin for b in boxes)


def detect_text(img, icon_boxes=()):
    """흰 글자(밝기 235 이상)와 검은 테두리(밝기 30 이하) 덩어리 가운데, 글자 크기로 가로로 3개 이상 늘어선 줄을 찾는다.
    이미 찾은 아이콘 상자(icon_boxes, 절반 해상도 좌표) 안의 덩어리는 아이콘 조각이므로 뺀다."""
    small = img.convert("L").resize((img.size[0] // 2, img.size[1] // 2), Image.BOX)
    w, h = small.size
    data = list(pixel_list(small))
    best = []
    for mask in ([1 if v >= 235 else 0 for v in data], [1 if v <= 30 else 0 for v in data]):
        glyphs = [c for c in components(mask, w, h, min_pixels=15)
                  if TEXT_MIN_H <= c["h"] <= TEXT_MAX_H and 3 <= c["w"] <= TEXT_MAX_H and c["fill"] < 0.62
                  and classify_icon(c) is None and not inside_any(c["bbox"], icon_boxes)]
        glyphs.sort(key=lambda c: c["bbox"][0])
        for i, g in enumerate(glyphs):
            row = [g]
            for other in glyphs[i + 1:]:
                last = row[-1]
                same_line = abs(other["bbox"][3] - g["bbox"][3]) <= 0.35 * g["h"] + 3
                similar = 0.5 <= other["h"] / float(g["h"]) <= 2.0
                near = other["bbox"][0] - last["bbox"][2] <= 1.2 * g["h"]
                if same_line and similar and near and other["bbox"][0] > last["bbox"][0]:
                    row.append(other)
            if len(row) > len(best):
                best = row
    if len(best) >= 3:
        x0 = min(c["bbox"][0] for c in best)
        y0 = min(c["bbox"][1] for c in best)
        x1 = max(c["bbox"][2] for c in best)
        y1 = max(c["bbox"][3] for c in best)
        return {"glyphs": len(best), "bbox_half": [x0, y0, x1, y1]}
    return None


TEXT_LIKE_FORBIDDEN = ("워터마크", "판독 가능한 글자", "실제 로고", "실제 상표", "판독 가능한 개인정보")


def judge_elements(img, brief):
    """필수 요소(아이콘 모양으로 대응)와 글자 형태 금지 요소를 코드로 판정한다."""
    icons = detect_icons(img, brief["purpose"]["palette"])
    available = [i["shape"] for i in icons]
    met = []
    for req in brief["required_elements"]:
        if req["icon"] in available:
            available.remove(req["icon"])
            met.append(req["name"])
    # 아이콘 안 덩어리를 빼고 찾되, 빼지 않고도 글자가 TEXT_LONG_ROW개 이상 늘어서면 아이콘을 덮은 글자로 본다
    text = detect_text(img, [i["bbox"] for i in icons])
    if text is None:
        raw = detect_text(img)
        if raw and raw["glyphs"] >= TEXT_LONG_ROW:
            text = raw
    found = []
    if text:
        # 글자 줄은 장면 금지 요소 가운데 글자로 드러나는 항목으로 기록한다 (워터마크 우선)
        textual = [f for f in brief["forbidden_elements"] if f in TEXT_LIKE_FORBIDDEN]
        if "워터마크" in textual:
            found.append("워터마크")
        elif textual:
            found.append(textual[0])
        else:
            found.append("워터마크")
    return met, found, {"icons": icons, "text": text}


# ---------------------------------------------------------------------------
# 1) 검수 기록 채우기
# ---------------------------------------------------------------------------
def default_mode():
    return {"spec": "auto", "required_elements": "auto", "forbidden_elements": "auto",
            "style": {k: "auto" for k in STYLE_ITEMS}}


def fill_auto(root):
    briefs = load_briefs()
    path = os.path.join(root, RECORDS_PATH)
    old = {r["asset_id"]: r for r in read_json(path, "검수 기록")} if os.path.exists(path) else {}
    records = []
    for scene in SCENES:
        for version in VERSIONS:
            asset_id = "%s__prompt_%s" % (scene, version)
            prev = old.get(asset_id, {})
            mode = prev.get("mode") or default_mode()
            file_path = os.path.join(root, CANDIDATE_DIR, asset_id + ".png")
            rec = {
                "asset_id": asset_id,
                "scene_id": scene,
                "prompt_version": version,
                "mode": mode,
                "required_met": prev.get("required_met", []),
                "required_total": 2,
                "forbidden_found": prev.get("forbidden_found", []),
                "forbidden_human_checked": prev.get("forbidden_human_checked",
                                                    {f: None for f in briefs[scene]["forbidden_elements"]}),
                "style_scores": dict(prev.get("style_scores", {})),
                "style_metrics": {},
                "human_style_scores": prev.get("human_style_scores", {k: None for k in STYLE_ITEMS}),
                "style_rationale": prev.get("style_rationale", {k: "" for k in STYLE_ITEMS}),
                "detections": {},
            }
            try:
                with Image.open(file_path) as img:
                    img.load()
                    img = img.convert("RGB")
            except Exception as exc:
                rec["error"] = "이미지를 열 수 없다: %s" % type(exc).__name__
                records.append(rec)
                print("[Skip] %s %s" % (asset_id, rec["error"]))
                continue
            brief = briefs[scene]
            met, found, det = judge_elements(img, brief)
            if mode.get("required_elements") == "auto":
                rec["required_met"] = met
            if mode.get("forbidden_elements") == "auto":
                rec["forbidden_found"] = found
            rec["detections"] = det
            metrics = style_metrics(img, brief["purpose"]["palette"])
            auto_scores = style_scores_from_metrics(metrics)
            for item in STYLE_ITEMS:
                if mode["style"].get(item) == "auto":
                    rec["style_metrics"][item] = metrics[item]
                    rec["style_scores"][item] = auto_scores[item]
                else:
                    rec["style_scores"].setdefault(item, None)
            records.append(rec)
            print("[Filled] %s required=%d/2 forbidden=%s style=%s" % (
                asset_id, len(rec["required_met"]), ",".join(rec["forbidden_found"]) or "none",
                "/".join(str(rec["style_scores"].get(k)) for k in STYLE_ITEMS)))
    write_json_atomic(path, records)
    print("검수 기록 %d건 -> %s" % (len(records), RECORDS_PATH))
    return 0


def fill_service(root):
    """서비스 후보의 파일 형식·크기·색상 모드와 팔레트 지표를 채운다. 필수·금지 요소는 사람 판정 칸으로 둔다."""
    briefs = load_briefs()
    manifest = read_json(os.path.join(root, SERVICE_MANIFEST_PATH), "서비스 후보 매니페스트")
    if not isinstance(manifest, list) or not all(
            isinstance(m, dict) and m.get("asset_id") and m.get("filename") for m in manifest):
        raise InputError("서비스 후보 매니페스트는 asset_id 와 filename 이 있는 객체의 배열이어야 한다")
    path = os.path.join(root, SERVICE_RECORDS_PATH)
    old = {r["asset_id"]: r for r in read_json(path, "서비스 검수 기록")} if os.path.exists(path) else {}
    records = []
    for item in manifest:
        prev = old.get(item["asset_id"], {})
        rec = {
            "asset_id": item["asset_id"],
            "scene_id": item.get("scene_id"),
            "prompt_version": item.get("prompt_version"),
            "mode": prev.get("mode") or {"spec": "auto", "required_elements": "human",
                                         "forbidden_elements": "human",
                                         "style": {"palette": "auto", "lighting": "human",
                                                   "density": "human", "texture": "human"}},
            "required_met": prev.get("required_met", []),
            "required_total": 2,
            "forbidden_found": prev.get("forbidden_found", []),
            "style_scores": dict(prev.get("style_scores", {k: None for k in STYLE_ITEMS})),
            "style_metrics": {},
            "human_style_scores": prev.get("human_style_scores", {k: None for k in STYLE_ITEMS}),
            "style_rationale": prev.get("style_rationale", {k: "" for k in STYLE_ITEMS}),
        }
        file_path = os.path.join(root, item["filename"])
        try:
            with Image.open(file_path) as img:
                img.load()
                rec["file_format"], rec["width"], rec["height"], rec["color_mode"] = img.format, img.size[0], img.size[1], img.mode
                rgb = img.convert("RGB")
            brief = briefs.get(item.get("scene_id"))
            if brief:
                metrics = style_metrics(rgb, brief["purpose"]["palette"])
                scores = style_scores_from_metrics(metrics)
                for k in STYLE_ITEMS:
                    if rec["mode"]["style"].get(k) == "auto":
                        rec["style_metrics"][k] = metrics[k]
                        rec["style_scores"][k] = scores[k]
            print("[Filled] %s %s %dx%d %s" % (rec["asset_id"], rec["file_format"], rec["width"], rec["height"], rec["color_mode"]))
        except Exception as exc:
            rec["error"] = "이미지를 열 수 없다: %s" % type(exc).__name__
            print("[Skip] %s %s" % (rec["asset_id"], rec["error"]))
        records.append(rec)
    write_json_atomic(path, records)
    print("서비스 검수 기록 %d건 -> %s" % (len(records), SERVICE_RECORDS_PATH))
    return 0


# ---------------------------------------------------------------------------
# 2) 판정과 선별
# ---------------------------------------------------------------------------
def all_forbidden(rec):
    """코드가 찾은 금지 요소와 사람이 '있음'(true)으로 확인한 금지 요소를 합친다."""
    found = list(rec.get("forbidden_found") or [])
    for name, seen in (rec.get("forbidden_human_checked") or {}).items():
        if seen is True and name not in found:
            found.append(name)
    return found


def style_total(rec):
    scores = rec.get("style_scores", {})
    if any(scores.get(k) is None for k in STYLE_ITEMS):
        return None
    if any(scores.get(k) not in (0, 1, 2) for k in STYLE_ITEMS):
        raise InputError("%s 의 스타일 점수는 0, 1, 2 가운데 하나여야 한다: %s" % (rec.get("asset_id"), scores))
    return sum(int(scores[k]) for k in STYLE_ITEMS)


def score_gap(rec):
    """항목별 (코드 - 사람) 차이와 합계 차이. 사람 점수가 빈 항목은 빼고, 모두 비면 None."""
    code = rec.get("style_scores") or {}
    human = rec.get("human_style_scores") or {}
    gap = {}
    for k in STYLE_ITEMS:
        if human.get(k) in (0, 1, 2) and code.get(k) in (0, 1, 2):
            gap[k] = int(code[k]) - int(human[k])
    if not gap:
        return None
    gap["total"] = sum(gap.values())
    return gap


def human_review_flag(gap):
    if gap is None:
        return False
    items = [v for k, v in gap.items() if k != "total"]
    return any(abs(v) >= HUMAN_GAP_ITEM for v in items) or abs(gap["total"]) >= HUMAN_GAP_TOTAL


def judge(records, spec, style_min):
    """후보별 4개 조건을 판정하고 장면별 선택을 정한다."""
    spec_by_id = {r["asset_id"]: r for r in spec}
    rec_by_id = {r["asset_id"]: r for r in records}
    rows = []
    for scene in SCENES:
        for version in VERSIONS:
            asset_id = "%s__prompt_%s" % (scene, version)
            rec = rec_by_id.get(asset_id)
            s = spec_by_id.get(asset_id)
            if rec is None:
                raise InputError("검수 기록에 %s 가 없다. --fill-auto 를 먼저 실행한다" % asset_id)
            total = style_total(rec)
            cond = {
                "spec_pass": bool(s and s.get("spec_pass")),
                "required_100": len(rec.get("required_met", [])) == rec.get("required_total", 2),
                "forbidden_0": len(all_forbidden(rec)) == 0,
                "style_ok": total is not None and total >= style_min,
            }
            rows.append({
                "asset_id": asset_id,
                "scene_id": scene,
                "prompt_version": version,
                "spec_check": "pass" if cond["spec_pass"] else "reject",
                "spec_reasons": (s or {}).get("reasons", ["missing_in_spec_check"]),
                "required_met": len(rec.get("required_met", [])),
                "required_total": rec.get("required_total", 2),
                "required_missing": [],
                "forbidden_found": all_forbidden(rec),
                "style_scores": rec.get("style_scores", {}),
                "style_score": total,
                "conditions": cond,
                "decision": None,
                "reason": "",
            })
            rows[-1]["score_gap"] = score_gap(rec)
            rows[-1]["human_review_flag"] = human_review_flag(rows[-1]["score_gap"])
    for scene in SCENES:
        group = [r for r in rows if r["scene_id"] == scene]
        ok = [r for r in group if all(r["conditions"].values())]
        if ok:
            ok.sort(key=lambda r: (-r["style_score"], TIE_BREAK.index(r["prompt_version"])))
            chosen = ok[0]
        else:
            chosen = None
        for r in group:
            if chosen is None:
                r["decision"] = "regenerate"
                r["reason"] = "같은 장면에 4개 조건을 모두 충족한 후보가 없어 재생성 대상이다(%s)." % fail_text(r, style_min)
            elif r is chosen:
                r["decision"] = "select"
                tie = [o for o in ok if o["style_score"] == r["style_score"]]
                extra = " 동점 후보가 있어 동점 규칙(%s 우선)으로 골랐다." % ">".join(TIE_BREAK) if len(tie) > 1 else ""
                r["reason"] = "4개 조건을 모두 충족하고 장면에서 스타일 합계가 가장 높다(%d점).%s" % (r["style_score"], extra)
            elif all(r["conditions"].values()):
                r["decision"] = "reject"
                if r["style_score"] == chosen["style_score"]:
                    r["reason"] = "4개 조건을 충족했고 %s와 스타일 합계가 같지만(%d점) 동점 규칙(%s 우선)으로 선택되지 않았다." % (
                        chosen["asset_id"], r["style_score"], ">".join(TIE_BREAK))
                else:
                    r["reason"] = "4개 조건은 충족했지만 %s(%d점)가 더 높아 선택되지 않았다." % (chosen["asset_id"], chosen["style_score"])
            else:
                r["decision"] = "reject"
                r["reason"] = "%s." % fail_text(r, style_min)
    return rows


def fail_text(r, style_min):
    parts = []
    c = r["conditions"]
    if not c["spec_pass"]:
        parts.append("규격 탈락(%s)" % ", ".join(r["spec_reasons"]) if r["spec_reasons"] else "규격 탈락")
    if not c["required_100"]:
        parts.append("필수 요소 %d/%d" % (r["required_met"], r["required_total"]))
    if not c["forbidden_0"]:
        parts.append("금지 요소 발견(%s)" % ", ".join(r["forbidden_found"]))
    if not c["style_ok"]:
        if r["style_score"] is None:
            parts.append("스타일 점수 미기입")
        else:
            parts.append("스타일 합계 %d점이 합격선 %d점 미만" % (r["style_score"], style_min))
    return ", ".join(parts) if parts else "조건 충족"


def copy_finals(rows, root, final_dir):
    target = os.path.join(root, final_dir) if not os.path.isabs(final_dir) else final_dir
    os.makedirs(target, exist_ok=True)
    keep = set()
    for r in rows:
        if r["decision"] == "select":
            src = os.path.join(root, CANDIDATE_DIR, r["asset_id"] + ".png")
            dst = os.path.join(target, r["asset_id"] + ".png")
            shutil.copyfile(src, dst)
            keep.add(r["asset_id"] + ".png")
    # 이전 실행에서 남은 최종 이미지(이번에 선택되지 않은 장면 카드)는 지운다
    for name in os.listdir(target):
        if name.startswith("scene_") and name.endswith(".png") and name not in keep:
            os.remove(os.path.join(target, name))
    return target


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="검수 기록으로 후보를 판정하고 장면마다 1개를 선택한다")
    parser.add_argument("--style-min", type=int, default=6, help="스타일 합계 합격선 (기본 6)")
    parser.add_argument("--output", default=None,
                        help="판정 요약 파일 위치 (기본 reports/review_summary.json, 확장자가 없으면 .json 을 붙인다)")
    parser.add_argument("--final-dir", default=None,
                        help="최종 이미지 폴더 (기본 outputs/final, --output 만 바꾸면 <output>_final)")
    parser.add_argument("--root", default=".", help="기준 폴더")
    parser.add_argument("--fill-auto", action="store_true", help="코드 판정 항목을 계산해 검수 기록을 채운다")
    parser.add_argument("--service", action="store_true", help="--fill-auto 와 함께: 서비스 후보 검수 기록을 채운다")
    args = parser.parse_args(argv)
    if not 0 <= args.style_min <= 8:
        parser.error("--style-min 은 0~8 사이여야 한다")
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.service:  # --service 는 --fill-auto 없이 써도 서비스 기록 채우기로 처리한다
            return fill_service(args.root)
        if args.fill_auto:
            return fill_auto(args.root)
        records = read_json(os.path.join(args.root, RECORDS_PATH), "검수 기록")
        spec = read_json(os.path.join(args.root, SPEC_PATH), "규격 검사 결과")
        rows = judge(records, spec, args.style_min)
    except InputError as exc:
        print("[Error] %s" % exc, file=sys.stderr)
        return 2

    output = args.output or DEFAULT_SUMMARY
    if not output.endswith(".json"):
        output += ".json"
    if args.final_dir:
        final_dir = args.final_dir
    elif args.output:
        final_dir = os.path.splitext(output)[0] + "_final"
    else:
        final_dir = DEFAULT_FINAL_DIR

    for r in rows:
        print("asset_id: %s spec_check: %s required_elements: %d/%d forbidden_elements: %s style_score: %s decision: %s reason: %s" % (
            r["asset_id"], r["spec_check"], r["required_met"], r["required_total"],
            ",".join(r["forbidden_found"]) or "none",
            "-" if r["style_score"] is None else r["style_score"], r["decision"], r["reason"]))

    copy_finals(rows, args.root, final_dir)
    selected = [r for r in rows if r["decision"] == "select"]
    regenerate_scenes = sorted({r["scene_id"] for r in rows if r["decision"] == "regenerate"})
    summary = {
        "style_min": args.style_min,
        "final_dir": final_dir.replace(os.sep, "/"),
        "tie_break": list(TIE_BREAK),
        "final_style_average": round(sum(r["style_score"] for r in selected) / len(selected), 3) if selected else None,
        "regenerate_scenes": regenerate_scenes,
        "human_review_rule": {"item_gap": HUMAN_GAP_ITEM, "total_gap": HUMAN_GAP_TOTAL},
        "candidates": rows,
    }
    out_path = output if os.path.isabs(output) else os.path.join(args.root, output)
    write_json_atomic(out_path, summary)

    count = lambda key: sum(1 for r in rows if not r["conditions"][key])
    missing_human = sum(1 for rec in records if any(v is None for v in (rec.get("human_style_scores") or {}).values()))
    print("후보 %d / 규격 탈락 %d / 금지 요소 탈락 %d / 필수 요소 누락 %d / 스타일 합계 미달 %d / 최종 %d" % (
        len(rows), count("spec_pass"), count("forbidden_0"), count("required_100"), count("style_ok"), len(selected)))
    flagged = [r["asset_id"] for r in rows if r.get("human_review_flag")]
    if flagged:
        print("[Review] 사람 재검토 필요 %d건 (한 항목 차이 %d 이상 또는 합계 차이 %d 이상): %s" % (
            len(flagged), HUMAN_GAP_ITEM, HUMAN_GAP_TOTAL, ", ".join(flagged)))
    else:
        print("[Review] 사람 재검토 필요 후보 없음")
    if missing_human:
        print("[Warn] 사람 점수(human_style_scores)가 비어 있는 후보 %d건" % missing_human, file=sys.stderr)
    if regenerate_scenes:
        print("[Regenerate] %s" % ", ".join(regenerate_scenes))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
