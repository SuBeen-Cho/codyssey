"""후보 생성 명령: 장면 브리프와 프롬프트 렌더 지시로 후보 PNG 18개와 자산 매니페스트를 만든다.

실행 예: python scripts/generate_t01_public_samples.py --seed-base 4100
"""
import argparse
import hashlib
import json
import os
import platform
import random
import re
import sys
import tempfile
from datetime import datetime

import PIL
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

SIZE = (1024, 1024)

# 렌더 지시가 없을 때 쓰는 값. 이 값이면 대비, 외곽선, 조명, 질감 효과가 더해지지 않는다.
NO_EFFECT = {"contrast": 1.0, "outline_px": 0, "light": "none", "grain": "dots"}

CENTER_SHAPES = ("circle", "square", "triangle", "diamond", "hexagon", "arch")
ICON_KINDS = ("square", "circle", "triangle")


def hex_to_rgb(code):
    """'#RRGGBB' 를 (R, G, B) 로 바꾼다."""
    code = code.lstrip("#")
    return tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))


def _contrast_color(rgb):
    """배경 밝기에 따라 잘 보이는 아이콘 색(밝은 색 또는 어두운 색)을 고른다."""
    r, g, b = rgb
    return (24, 24, 24) if (0.299 * r + 0.587 * g + 0.114 * b) >= 128 else (240, 240, 240)


def draw_background(img, palette):
    """첫째 팔레트 색에서 둘째 팔레트 색으로 위에서 아래로 섞어 배경을 채운다."""
    top, bottom = palette[0], palette[1]
    w, h = img.size
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = 0.35 * y / max(h - 1, 1)
        color = tuple(round(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line([(0, y), (w, y)], fill=color)


def draw_center_shape(draw, shape, color, center, radius):
    """중심 도형을 그린다. shape 는 CENTER_SHAPES 가운데 하나이다."""
    cx, cy = center
    r = radius
    if shape == "circle":
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
    elif shape == "square":
        draw.rectangle([cx - r, cy - r, cx + r, cy + r], fill=color)
    elif shape == "triangle":
        draw.polygon([(cx, cy - r), (cx + r, cy + r), (cx - r, cy + r)], fill=color)
    elif shape == "diamond":
        draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=color)
    elif shape == "hexagon":
        k = r // 2
        draw.polygon([(cx - k, cy - r), (cx + k, cy - r), (cx + r, cy), (cx + k, cy + r), (cx - k, cy + r), (cx - r, cy)], fill=color)
    elif shape == "arch":
        draw.pieslice([cx - r, cy - r, cx + r, cy + r], 180, 360, fill=color)
        draw.rectangle([cx - r, cy, cx + r, cy + r], fill=color)
    else:
        raise ValueError("알 수 없는 중심 도형: %s (가능한 값: %s)" % (shape, ", ".join(CENTER_SHAPES)))


def draw_icon(draw, kind, box, color, outline_px=0, outline_color=None):
    """필수 요소 아이콘 하나를 box(x0, y0, x1, y1) 안에 그린다. kind 는 ICON_KINDS 가운데 하나이다."""
    x0, y0, x1, y1 = box
    width = int(outline_px)
    line = outline_color if (width > 0 and outline_color is not None) else None
    if kind == "square":
        draw.rectangle(box, fill=color, outline=line, width=width)
    elif kind == "circle":
        draw.ellipse(box, fill=color, outline=line, width=width)
    elif kind == "triangle":
        points = [((x0 + x1) // 2, y0), (x1, y1), (x0, y1)]
        draw.polygon(points, fill=color)
        if line is not None:
            draw.line(points + [points[0]], fill=line, width=width)
    else:
        raise ValueError("알 수 없는 아이콘 모양: %s (가능한 값: %s)" % (kind, ", ".join(ICON_KINDS)))


def _overlaps(a, b, gap):
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def place_icons(rng, count, canvas, icon_size, avoid_box, gap=16):
    """아이콘 count 개의 자리를 중심 도형(avoid_box)과 서로 겹치지 않게 고른다."""
    w, h = canvas
    margin = 24
    boxes = []
    for _ in range(count):
        for _attempt in range(200):
            x = rng.randint(margin, w - margin - icon_size)
            y = rng.randint(margin, h - margin - icon_size)
            box = (x, y, x + icon_size, y + icon_size)
            if not _overlaps(box, avoid_box, gap) and all(not _overlaps(box, b, gap) for b in boxes):
                boxes.append(box)
                break
        else:
            raise RuntimeError("아이콘 자리를 찾지 못함. icon_size 를 줄이거나 중심 도형을 작게 한다")
    return boxes


def draw_noise(img, rng, grain, count, color):
    """노이즈 점을 그린다. grain 이 'dots' 이면 작은 점을, 'paper' 이면 무광 종이 같은 잔 얼룩을 흩뿌린다."""
    w, h = img.size
    draw = ImageDraw.Draw(img)
    if grain == "dots":
        for _ in range(count):
            x, y = rng.randrange(w), rng.randrange(h)
            r = rng.randint(1, 3)
            draw.ellipse([x - r, y - r, x + r, y + r], fill=color)
    elif grain == "paper":
        for _ in range(count * 4):
            x, y = rng.randrange(w), rng.randrange(h)
            base = img.getpixel((x, y))[:3]
            shift = rng.randint(-18, 18)
            draw.point((x, y), fill=tuple(max(0, min(255, c + shift)) for c in base))
    else:
        raise ValueError("알 수 없는 grain: %s (가능한 값: dots, paper)" % grain)


def apply_contrast(img, factor):
    """대비 계수를 적용한다. 1.0 이면 그대로이다."""
    return img if float(factor) == 1.0 else ImageEnhance.Contrast(img).enhance(float(factor))


def apply_light(img, light):
    """light 가 'top_left' 이면 왼쪽 위에 반투명 타원형 조명을 더한다. 'none' 이면 그대로이다."""
    if light == "none":
        return img
    if light != "top_left":
        raise ValueError("알 수 없는 light: %s (가능한 값: none, top_left)" % light)
    w, h = img.size
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([-w // 4, -h // 4, w // 2, h // 2], fill=(255, 250, 230, 70))
    return Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")


def _paste_scaled_text(img, text, height):
    """기본 비트맵 글꼴로 작게 쓴 글자를 height 높이 가까이 키워 흰 글자와 검은 테두리로 붙인다."""
    small = Image.new("L", (8 * len(text) + 8, 24), 0)
    ImageDraw.Draw(small).text((4, 4), text, fill=255, font=ImageFont.load_default())
    small = small.crop(small.getbbox())
    scale = max(1, height // small.size[1])
    nearest = getattr(Image, "Resampling", Image).NEAREST
    mask = small.resize((small.size[0] * scale, small.size[1] * scale), nearest)
    edge = mask.filter(ImageFilter.MaxFilter(5))
    x = (img.size[0] - mask.size[0]) // 2
    y = img.size[1] - mask.size[1] - img.size[1] // 12
    img.paste((0, 0, 0), (x, y), edge)
    img.paste((255, 255, 255), (x, y), mask)


def draw_watermark(img, text="SAMPLE"):
    """이미지 가운데 아래쪽에 워터마크 글자를 그린다."""
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=max(24, img.size[0] // 10))
    except TypeError:
        # Pillow 10.1 이전에는 기본 글꼴의 크기를 정할 수 없어, 작은 기본 글꼴로 쓴 글자를 키워 붙인다
        _paste_scaled_text(img, text, max(24, img.size[0] // 10))
        return
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    x = (img.size[0] - (right - left)) // 2
    y = img.size[1] - (bottom - top) - img.size[1] // 12
    draw.text((x, y), text, fill=(255, 255, 255), font=font, stroke_width=2, stroke_fill=(0, 0, 0))


def render_candidate(rng, palette, center_shape, icons, render=None, size=SIZE,
                     max_shift=40, center_radius=200, icon_size=120, noise_count=600):
    """후보 이미지 한 장을 그려 RGB 이미지로 돌려준다.

    rng          : seed 로 만든 난수 생성기(random.Random). 난수는 이 순서로만 쓴다.
                   1) 중심 도형 위치 이동 2) 아이콘 자리 3) 노이즈 점
    palette      : 장면 팔레트 2색. '#RRGGBB' 문자열 두 개
    center_shape : 중심 도형 이름 (CENTER_SHAPES 가운데 하나)
    icons        : 필수 요소 아이콘 모양 목록 (ICON_KINDS 에서 하나씩). 빼려는 아이콘은 넣지 않는다
    render       : 렌더 지시 dict. 키는 contrast, outline_px, light, grain 이고 값은 문자열이어도 된다.
                   빠진 키는 NO_EFFECT 의 값으로 그린다
    size         : (너비, 높이)
    나머지 인자(이동 폭, 도형 크기, 아이콘 크기, 노이즈 점 수)는 직접 정해 바꿀 수 있다.
    """
    settings = dict(NO_EFFECT)
    settings.update(render or {})
    pal = [hex_to_rgb(c) for c in palette]
    w, h = size
    img = Image.new("RGB", size)
    draw_background(img, pal)
    draw = ImageDraw.Draw(img)

    # 1) 중심 도형 위치 이동
    dx = rng.randint(-max_shift, max_shift)
    dy = rng.randint(-max_shift, max_shift)
    center = (w // 2 + dx, h // 2 + dy)
    radius = min(center_radius, min(w, h) // 4)
    draw_center_shape(draw, center_shape, pal[1], center, radius)
    avoid = (center[0] - radius, center[1] - radius, center[0] + radius, center[1] + radius)

    # 2) 아이콘 자리
    icon_color = _contrast_color(pal[0])
    outline_color = _contrast_color(icon_color)
    for kind, box in zip(icons, place_icons(rng, len(icons), size, icon_size, avoid)):
        draw_icon(draw, kind, box, icon_color, int(settings["outline_px"]), outline_color)

    # 3) 노이즈 점
    draw_noise(img, rng, settings["grain"], noise_count, pal[1])

    img = apply_contrast(img, settings["contrast"])
    img = apply_light(img, settings["light"])
    return img.convert("RGB")


# ---------------------------------------------------------------------------
# 생성 명령 (seed 계산, 렌더 지시 읽기, 오류 샘플, 매니페스트)
# ---------------------------------------------------------------------------
VERSIONS = ("v1", "v2", "v3")
MODEL_NAME = "public-mock-v1"
LICENSE = "CC0-1.0"
SOURCE = "public_procedural_rule"
DIGITAL_SOURCE_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/algorithmicMedia"
BRIEFS_PATH = os.path.join("fixtures", "t01_briefs.json")
PROMPTS_DIR = "prompts"
CANDIDATE_DIR = os.path.join("fixtures", "t01_candidates")
MANIFEST_PATH = os.path.join("fixtures", "t01_candidates_manifest.json")
PNG_OPTIONS = {"compress_level": 6, "optimize": False}

# 렌더 지시 키와 값 변환·검사 규칙
RENDER_KEYS = {
    "contrast": float,
    "outline_px": int,
    "light": str,
    "grain": str,
    "noise_count": int,
}
RENDER_CHOICES = {"light": ("none", "top_left"), "grain": ("dots", "paper")}

# 공개 오류 샘플 3건: 검사가 결함을 잡는지 확인하려고 일부러 넣는 오류
ERROR_SAMPLES = {
    "scene_02__prompt_v1": {"kind": "size", "size": (768, 1024),
                            "issue": "spec: 768x1024 크기로 만든 규격 위반"},
    "scene_04__prompt_v1": {"kind": "watermark", "text": "SAMPLE",
                            "issue": "forbidden: SAMPLE 워터마크를 그린 금지 요소"},
    "scene_05__prompt_v2": {"kind": "drop_icon", "element": "책장",
                            "issue": "required: 필수 요소 책장 아이콘을 뺀 누락"},
}


class InputError(Exception):
    """브리프나 프롬프트 파일이 잘못되어 생성을 시작할 수 없을 때 쓰는 예외"""


def compute_seed(seed_base, scene_no, version_no):
    """seed 식: --seed-base + 장면 번호 * 10 + 버전 번호"""
    return seed_base + scene_no * 10 + version_no


def parse_render(text, source="prompt"):
    """프롬프트 끝 [render] 줄 아래의 키=값 줄을 읽어 렌더 지시 dict 로 돌려준다."""
    lines = text.splitlines()
    marks = [i for i, line in enumerate(lines) if line.strip() == "[render]"]
    if not marks:
        return {}
    render = {}
    for raw in lines[marks[-1] + 1:]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise InputError("%s: 렌더 지시는 키=값 꼴이어야 한다: %r" % (source, line))
        key, value = (part.strip() for part in line.split("=", 1))
        if key not in RENDER_KEYS:
            raise InputError("%s: 알 수 없는 렌더 키 %r (가능한 키: %s)" % (source, key, ", ".join(RENDER_KEYS)))
        try:
            converted = RENDER_KEYS[key](value)
        except ValueError:
            raise InputError("%s: %s 값 %r 을 읽을 수 없다" % (source, key, value))
        if key in RENDER_CHOICES and converted not in RENDER_CHOICES[key]:
            raise InputError("%s: %s 값은 %s 가운데 하나여야 한다" % (source, key, "/".join(RENDER_CHOICES[key])))
        if key in ("contrast",) and converted <= 0:
            raise InputError("%s: contrast 는 0보다 커야 한다" % source)
        if key in ("outline_px", "noise_count") and converted < 0:
            raise InputError("%s: %s 는 0 이상이어야 한다" % (source, key))
        render[key] = converted
    return render


def prompt_sentence(text):
    """[render] 줄 위의 프롬프트 문장 부분만 돌려준다."""
    lines = text.splitlines()
    marks = [i for i, line in enumerate(lines) if line.strip() == "[render]"]
    return "\n".join(lines[:marks[-1]] if marks else lines).strip()


HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
STYLE_RULE_KEYS = ("palette", "lighting", "density", "texture")


def _nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def load_briefs(path):
    """브리프 파일을 읽고 형식을 검사한다. 잘못되면 InputError 를 낸다(종료 코드 2)."""
    if not os.path.exists(path):
        raise InputError("브리프 파일이 없다: %s" % path)
    with open(path, encoding="utf-8") as f:
        try:
            briefs = json.load(f)
        except json.JSONDecodeError as exc:
            raise InputError("브리프 JSON 을 읽을 수 없다: %s" % exc)
    if not isinstance(briefs, list) or len(briefs) != 6:
        raise InputError("브리프는 장면 6개의 JSON 배열이어야 한다")
    for i, brief in enumerate(briefs, start=1):
        expected = "scene_%02d" % i
        if not isinstance(brief, dict) or brief.get("scene_id") != expected:
            raise InputError("%d번째 브리프는 scene_id 가 %s 인 객체여야 한다" % (i, expected))
        purpose = brief.get("purpose")
        if not isinstance(purpose, dict):
            raise InputError("%s: purpose(주제, 팔레트, 중심 도형) 객체가 필요하다" % expected)
        if not _nonempty_str(purpose.get("theme")):
            raise InputError("%s: 장면 주제(theme)가 비어 있다" % expected)
        palette = purpose.get("palette")
        if not isinstance(palette, list) or len(palette) != 2:
            raise InputError("%s: 팔레트는 2색이어야 한다" % expected)
        for code in palette:
            if not (isinstance(code, str) and HEX_RE.match(code)):
                raise InputError("%s: 팔레트 색은 #RRGGBB 꼴이어야 한다: %r" % (expected, code))
        if purpose.get("center_shape") not in CENTER_SHAPES:
            raise InputError("%s: 중심 도형은 %s 가운데 하나여야 한다" % (expected, ", ".join(CENTER_SHAPES)))
        required = brief.get("required_elements")
        if (not isinstance(required, list) or len(required) != 2
                or any(not isinstance(r, dict) or not _nonempty_str(r.get("name"))
                       or r.get("icon") not in ICON_KINDS for r in required)):
            raise InputError("%s: 필수 요소 2개에 이름(name)과 아이콘 모양(%s)이 필요하다" % (expected, ", ".join(ICON_KINDS)))
        forbidden = brief.get("forbidden_elements")
        if not isinstance(forbidden, list) or len(forbidden) != 2 or not all(_nonempty_str(f) for f in forbidden):
            raise InputError("%s: 금지 요소는 비어 있지 않은 문자열 2개여야 한다" % expected)
        rules = brief.get("style_rules")
        if not isinstance(rules, dict) or sorted(rules) != sorted(STYLE_RULE_KEYS):
            raise InputError("%s: 스타일 규칙은 %s 4개여야 한다" % (expected, ", ".join(STYLE_RULE_KEYS)))
    return briefs


def load_prompts(prompts_dir):
    prompts = {}
    for version in VERSIONS:
        path = os.path.join(prompts_dir, version + ".txt")
        if not os.path.exists(path):
            raise InputError("프롬프트 파일이 없다: %s" % path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        prompts[version] = {"path": path, "text": text, "render": parse_render(text, path)}
    return prompts


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path, data):
    """임시 파일에 먼저 쓰고 os.replace 로 바꿔 반쯤 쓰인 파일이 남지 않게 한다."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def save_png_atomic(img, path):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".png.tmp")
    os.close(fd)
    img.save(tmp, "PNG", **PNG_OPTIONS)
    os.replace(tmp, path)


def mock_fail_targets():
    """환경 변수 MOCK_FAIL_AT=scene_03:v2 (쉼표로 여러 개) 를 asset_id 집합으로 바꾼다."""
    value = os.environ.get("MOCK_FAIL_AT", "").strip()
    targets = set()
    for item in filter(None, (v.strip() for v in value.split(","))):
        if ":" not in item:
            raise InputError("MOCK_FAIL_AT 은 scene_03:v2 꼴이어야 한다: %r" % item)
        scene, version = item.split(":", 1)
        targets.add("%s__prompt_%s" % (scene, version))
    return targets


def build_candidate(brief, version, seed, render):
    """장면 하나, 버전 하나의 후보 이미지를 그린다. 공개 오류 샘플이면 오류를 넣는다."""
    asset_id = "%s__prompt_%s" % (brief["scene_id"], version)
    error = ERROR_SAMPLES.get(asset_id)
    required = brief["required_elements"]
    if error and error["kind"] == "drop_icon":
        required = [r for r in required if r["name"] != error["element"]]
    size = error["size"] if error and error["kind"] == "size" else SIZE
    extra = {}
    if "noise_count" in render:
        extra["noise_count"] = render["noise_count"]
    rng = random.Random(seed)
    img = render_candidate(rng, brief["purpose"]["palette"], brief["purpose"]["center_shape"],
                           [r["icon"] for r in required],
                           render={k: v for k, v in render.items() if k != "noise_count"},
                           size=size, **extra)
    if error and error["kind"] == "watermark":
        draw_watermark(img, error["text"])
    return img, error


def generator_info():
    return {
        "script": "scripts/generate_t01_public_samples.py",
        "python": platform.python_version(),
        "pillow": PIL.__version__,
        "platform": platform.platform(),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="공개 생성 규칙으로 후보 18개와 자산 매니페스트를 만든다")
    parser.add_argument("--seed-base", type=int, default=4100, help="seed 식의 4100 자리")
    parser.add_argument("--root", default=".", help="출력 폴더")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        briefs = load_briefs(BRIEFS_PATH)
        prompts = load_prompts(PROMPTS_DIR)
        fail_targets = mock_fail_targets()
    except InputError as exc:
        print("[Error] %s" % exc, file=sys.stderr)
        return 2

    generated_at = datetime.now().astimezone().replace(microsecond=0).isoformat()
    manifest = []
    failed = 0
    for i, brief in enumerate(briefs, start=1):
        for j, version in enumerate(VERSIONS, start=1):
            asset_id = "%s__prompt_%s" % (brief["scene_id"], version)
            rel = "/".join(["fixtures", "t01_candidates", asset_id + ".png"])
            seed = compute_seed(args.seed_base, i, j)
            record = {
                "asset_id": asset_id,
                "scene_id": brief["scene_id"],
                "prompt_version": version,
                "filename": rel,
                "model": MODEL_NAME,
                "seed_or_request_id": str(seed),
                "generated_at": generated_at,
                "source": SOURCE,
                "license": LICENSE,
                "expected_sample_issue": None,
                "status": "ok",
                "prompt_file": "prompts/%s.txt" % version,
                "render": prompts[version]["render"],
                "digital_source_type": DIGITAL_SOURCE_TYPE,
                "generator": generator_info(),
            }
            try:
                if asset_id in fail_targets:
                    raise RuntimeError("MOCK_FAIL_AT 으로 지정한 모의 생성 실패")
                img, error = build_candidate(brief, version, seed, prompts[version]["render"])
                path = os.path.join(args.root, CANDIDATE_DIR, asset_id + ".png")
                save_png_atomic(img, path)
                if error:
                    record["expected_sample_issue"] = error["issue"]
                record.update({
                    "width": img.size[0], "height": img.size[1], "mode": img.mode,
                    "sha256": sha256_file(path),
                    "pixel_sha256": hashlib.sha256(img.tobytes()).hexdigest(),
                })
                print("[Generated] %s seed=%d" % (asset_id, seed))
            except Exception as exc:  # 한 장이 실패해도 기록만 남기고 다음 후보로 넘어간다
                failed += 1
                record["status"] = "failed"
                record["error"] = "%s: %s" % (type(exc).__name__, exc)
                if asset_id in ERROR_SAMPLES:
                    record["expected_sample_issue"] = ERROR_SAMPLES[asset_id]["issue"]
                print("[Failed] %s %s" % (asset_id, record["error"]))
            manifest.append(record)

    write_json_atomic(os.path.join(args.root, MANIFEST_PATH), manifest)
    print("후보 %d / 생성 %d / 실패 %d" % (len(manifest), len(manifest) - failed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
