# codyssey

게임 장면 카드 후보를 만들고, 규격 검사 → 검수·선별 → 패키지 검증까지 명령으로 다시 실행하는 저장소.

## 설치

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

- 확인한 환경: macOS, Python 3.14.5, Pillow 12.2.0, pytest 9.1.1
- Python 3.8~3.9 에서는 Pillow 12 를 설치할 수 없으므로 Pillow 10.x/11.x 가 설치된다. Pillow 버전이 다르면 PNG 파일 바이트가 다를 수 있다(아래 '재현성' 참고).

## 실행 순서

```bash
# 1) 후보 18개와 자산 매니페스트 생성
python scripts/generate_t01_public_samples.py --seed-base 4100

# 2) 규격 검사 -> reports/spec_check.json
python scripts/check_t01_candidates.py

# 3) 검수 기록 채우기 (코드 판정 항목) -> reviews/review_records.json
python scripts/review_t01_candidates.py --fill-auto
#    사람 점수(human_style_scores)와 근거(style_rationale)는 이 파일에 직접 적는다

# 4) 판정과 선별 -> reports/review_summary.json, outputs/final/
python scripts/review_t01_candidates.py --style-min 6

# 5) 합격선만 바꾼 재실행 (이미지를 다시 만들지 않음, 결과는 다른 위치)
python scripts/review_t01_candidates.py --style-min 7 --output reports/review_summary_style7

# 6) 서비스 후보 검수 기록 채우기 -> reviews/service_review_records.json
#    먼저 서비스 이미지를 fixtures/service_candidates/ 에 두고 fixtures/service_candidates_manifest.json 을 작성한다
python scripts/review_t01_candidates.py --fill-auto --service

# 7) 패키지 검증
python scripts/validate_t01_package.py

# 테스트
python -m pytest -q tests
```

## 명령 요약

| 명령 | 인자 | 종료 코드 |
|---|---|---|
| `generate_t01_public_samples.py` | `--seed-base` (기본 4100), `--root` | 0 정상 / 1 생성 실패 포함 / 2 입력 오류 |
| `check_t01_candidates.py` | `--root` | 0 정상(규격 탈락 포함) / 1 구조 오류 |
| `review_t01_candidates.py` | `--style-min` (기본 6), `--output`, `--final-dir`, `--fill-auto`, `--service` | 0 정상 / 1 재생성 대상 있음 / 2 입력 오류 |
| `validate_t01_package.py` | `--root`, `--style-min` (기본 6) | 0 통과 / 1 어긋남 |

- seed 식: `--seed-base + 장면 번호 * 10 + 버전 번호` (예: scene_04, v1 → 4141)
- 생성 실패 재현: `MOCK_FAIL_AT=scene_03:v2 python scripts/generate_t01_public_samples.py`
- `--output` 만 바꾸면 최종 이미지는 `<output>_final/` 에 복사되어 `outputs/final/` 을 덮어쓰지 않는다.

## 선별 규칙

- 최종 후보가 되려면 아래 4개 조건을 충족해야 한다.
  - 규격 통과: PNG 형식일 것, 크기가 1024×1024일 것, 색상 모드가 RGB 또는 RGBA(4채널)일 것. 파일을 직접 열어 확인해야 한다.
  - 필수 요소 100%: 브리프의 필수 요소 2개가 모두 보일 것. 중심 도형이 아니라 각 요소의 아이콘이 배경과 구분되어 보이는지로 판정한다. 예시로, scene_05 v2는 책장 아이콘이 없어 필수 요소 1/2로 탈락했다.
  - 금지 요소 0건: 브리프의 금지 요소 2개가 하나도 없을 것. 서비스가 붙인 로고나 워터마크도 금지 요소에 해당하면 발견으로 본다. 예시로, scene_04 v1에서는 SAMPLE 글자가, scene_02, scene_03 서비스 후보 모두(r2 포함)에서는 오른쪽 아래 Gemini 로고가 발견되었다.
  - 스타일 합계 ≥ 합격선: 팔레트, 조명, 구도 밀도, 재질 4항목의 0~2점 합계가 합격선(기본 6점) 이상일 것.
  - 합격선 변경: `python scripts/review_t01_candidates.py --style-min 7 --output reports/review_summary_style7`
- 장면마다 4개 조건을 모두 지킨 후보 가운데 스타일 합계(style_scores)가 가장 높은 후보를 select로, 나머지는 reject로 판정한다. 이번 결과에서 전체 후보의 점수는 3~8점이었고, 선택된 6장의 최고점은 8점, 최하점은 7점(scene_04 v3)이다.
- 동점이면 v3 > v2 > v1 순으로 고른다. 나중 버전일수록 브리프 항목을 더 많이 반영한 프롬프트이기 때문이다.
- 조건을 지킨 후보가 없는 장면은 그 장면의 후보를 regenerate로 판정하고, 명령은 종료 코드 1(재생성 필요)로 끝난다.
- 최종 6장의 스타일 평균 7점 이상은 합격선과 별개로 validate_t01_package.py가 확인하여, 평균이 7점 미만이면 [Fail] 줄을 출력하고 종료 코드 1(검증 실패)로 알린다.

## 재현성

- 같은 환경(같은 OS, Python, Pillow 버전)에서는 같은 명령이 같은 PNG 파일을 만든다. 매니페스트의 sha256(파일)으로 확인한다.
- 다른 환경에서는 Pillow 버전에 따라 PNG 압축 결과가 달라 파일 바이트가 다를 수 있다. 이때는 크기와 색상 모드가 같고 픽셀 차이가 최대 8 이하, 평균 1.0 이하이면 같은 결과로 본다. 매니페스트의 pixel_sha256(픽셀)도 함께 기록한다.
- 확인 결과: macOS Pillow 12.2.0과 Linux Pillow 12.3.0에서 18장을 비교했더니 파일 바이트는 모두 달랐지만 픽셀은 모두 같았다.
- seed 재현 구현과 검증
  - 구현: 장면 i, 버전 j의 seed를 --seed-base + i×10 + j(기본 4100)로 계산하고, 이미지마다 random.Random(seed)로 독립된 난수 생성기를 만들어 중심 도형 위치, 아이콘 자리, 노이즈 점 순서로만 난수를 쓴다.
  - PNG는 compress_level 6, optimize 끔, 메타데이터 없이 저장하고, 매니페스트에 seed와 파일 sha256, 픽셀 sha256을 함께 기록한다.
  - 검증: 같은 명령을 두 번 실행해 같은 PNG가 나오는지와 seed-base를 바꾸면 그림이 달라지는지를 테스트로 확인했고, 임시 폴더에 18장을 다시 생성해 저장소의 18장과 픽셀이 모두 같음을 확인했다.
- 생성 시각: 매니페스트의 generated_at은 실행 시각을 기록해 실행할 때마다 바뀌지만, 이미지와 seed, 렌더 값은 바뀌지 않는다.
- 서비스 후보는 seed 재현을 보장하지 않으므로 픽셀이 같다고 주장하지 않고, 넣은 문장, 모델, 생성 시각으로 추적한다.

## 검수와 기록 원칙

- 정답표 미사용: 검사 코드는 매니페스트의 expected_sample_issue(오류 샘플 정답)를 판정에 쓰지 않고 이미지만 읽어 판정한다.
- 오류 샘플 활용: 크기를 768×1024로 만든 scene_02 v1, SAMPLE 워터마크를 그린 scene_04 v1, 책장 아이콘을 뺀 scene_05 v2로 검사가 결함을 맞는 이유로 잡는지 확인했다. 세 장은 각각 규격, 금지 요소, 필수 요소 검사에서 탈락했고, 지우지 않고 탈락으로 남겨 두었다.
- 사람 점수와 코드 점수: 검수 기록의 mode에 항목마다 auto(코드)와 human(사람)을 구분해 적고, 코드가 판정한 항목도 사람 점수를 human_style_scores에 따로 기록한다. 선택은 style_scores로 한다.
- 사용 범위: 로컬 파일과 JSON만 쓰며, 딥러닝 프레임워크, 데이터베이스, 클라우드 배포는 쓰지 않는다.
- 최종 이미지: outputs/final/의 6장은 선택된 후보 파일을 그대로 복사해 바이트가 같고, validate_t01_package.py가 이를 확인한다.
- 서비스 후보 분리: 서비스 후보는 최종 6장과 패키지 검증에 넣지 않고, 서비스 매니페스트와 서비스 검수 기록으로만 관리한다.

## 이미지 생성 서비스

- 사용 서비스: Gemini 앱 웹 화면 한 개만 사용했다. 모델 표시는 매니페스트의 model 값을 따른다.
- 요금: AI 요금제 없이 무료 계정으로 사용했다(https://support.google.com/gemini/answer/16275805).
- 사용 한도: 도움말 기준 무료 계정은 "Standard limits"로, 5시간마다 한도가 다시 채워지고 주간 한도가 있다. 받은 파일 크기는 1728×2304, 2048×2048이었다.
- 약관: Google 서비스 약관(2026-07-30 시행, https://policies.google.com/terms), 생성형 AI 금지 사용 정책(https://policies.google.com/terms/generative-ai/use-policy). 확인일 2026-12-13.
- 표시 워터마크: 한국 무료 계정은 Gemini 로고가 자동으로 붙고 SynthID도 들어간다(https://support.google.com/gemini/answer/17405358). 이 로고는 scene_03의 금지 요소인 워터마크로 판정했다.
  - 후처리 가능 여부: 생성형 AI 금지 사용 정책에는 표시 로고를 지우는 것을 직접 금지하는 조항은 없지만, 생성물을 사람이 만든 것처럼 출처를 속이는 것은 금지한다. 또 서비스 후보는 서비스가 준 형식과 크기 그대로 두는 것을 원칙으로 하므로, 로고를 후처리로 지우지 않고 그대로 금지 요소 발견으로 기록한다.
  - 실제 자산으로 사용 시: 표시 워터마크를 끌 수 있는 계정이나 설정으로 다시 생성하고, 스토어에 AI 생성 자산임을 공개한다. 로고를 지운 이미지를 쓰는 경우에도 매니페스트에 원본 파일과 후처리 내용을 함께 기록해야 한다.
- 생성 경향: 같은 프롬프트를 서로 다른 세션에서 생성하는 경우 테두리 장식, 화면 비율, 사물 배치처럼 이미지마다 편차가 컸다. 그러나 프롬프트에 이름으로 적은 요소(diamond 모양 상징, 작업대, 파란 수정)와 보라색 분위기는 세 장 모두에 나타났고, 버전에서 새로 더한 지시(v2의 정사각형 구도, v3의 왼쪽 위 따뜻한 빛)도 반영되는 경향을 보였다. 색 코드(#C7B3F5, #2A1B57)의 정확한 색은 맞지 않았지만 연보라에서 진보라로 이어지는 색 흐름은 어느 정도 반영되었고, 종이 질감 지시는 세 장 모두 반영되지 않았다. 질감을 "거친 무광 수채화지, 네 귀퉁이 포함"처럼 구체적으로 고친 r2에서는 종이 결이 보였지만, 표시 로고는 그대로 남았다.
