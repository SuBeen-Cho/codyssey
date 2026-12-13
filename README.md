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

<!-- 직접 작성: 4개 조건, 장면별 선택 방법, 동점 선택 규칙 -->

## 재현성

<!-- 직접 작성: 같은 환경/다른 환경에서 같은 결과로 보는 기준 -->

## 이미지 생성 서비스

<!-- 직접 작성: 사용한 서비스, 요금, 사용 한도, 약관, 확인일 -->
