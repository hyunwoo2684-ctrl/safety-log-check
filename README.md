# Safety Log Check

현장에서 기록한 **익명 안전점검 CSV**를 검사하고, 기준일 현재 열린 조치·완료·기한 초과·조치기한 미지정 건수를 항목별로 집계합니다. Python 3.9+에서 별도 설치나 업로드 없이 실행됩니다. 초기 버전이며 법정 문서나 위험성평가·시정조치 확인을 대체하지 않습니다.

```sh
python safety_log.py examples/sample.csv --as-of 2026-11-10
python -m unittest -v
```

Windows에서 `python`이 동작하지 않으면 `py`를 써보세요. 샘플 결과는 미완료 2건, 완료 1건이며, 미완료 중 기한 초과는 1건, 조치기한 미지정은 0건입니다.

| 열 | 입력 |
|---|---|
| id | 익명 점검번호 (영문 대문자로 시작, 대문자·숫자·하이픈 1~32자, 예: OBS-001). 이름이나 사번 금지 |
| observed_on | 발견일 (YYYY-MM-DD, 필수) |
| category | fall / electrical / lifting / fire / traffic / other |
| status | open / closed |
| due_on | 조치기한 (YYYY-MM-DD, 없으면 빈칸) |
| closed_on | 완료일 (closed일 때 날짜 필수, open은 빈칸) |

UTF-8 CSV만 받으며, 엑셀의 'CSV UTF-8'도 지원합니다(파일 최대 8 MiB, 단일 셀 최대 65,536자). 파일 크기 초과 또는 검사 중 파일 변경 감지 시 공통 읽기 오류로 중단합니다. 헤더 불일치, 추가 열, 중복 ID, 맞지 않는 날짜는 오류 위치(헤더 또는 줄 번호)를 표시하고 집계를 중단합니다(행 오류는 최대 100개까지 표시하며, 추가 행 오류가 나오면 한도 안내 후 중단). 잘못된 UTF-8 인코딩, 닫히지 않은 따옴표 등 CSV 구조 오류나 셀 글자 수 초과는 줄 번호 없이 공통 읽기 오류 메시지로 중단합니다(앞선 행 오류가 이미 파싱된 뒤 이어진 CSV 구조·인코딩 오류가 나면 기존 오류를 유지하고 안내를 덧붙입니다). 기준일이 조치기한과 같으면 초과가 아닙니다. 미완료 건의 조치기한이 비어 있으면 `no_due`에 포함하고, 기한 초과로 세지 않습니다. `no_due`와 `overdue`는 `open`에 포함되는 건수입니다. 기준일 뒤 발견 건은 집계에서 빼고, 기준일 뒤 완료된 건은 기준일 기준 미완료로 셉니다. 조치가 재개된 이력이 있는 경우를 복원하지는 않습니다. 출력은 집계만 담지만, 소수 건의 집계도 공개 전에 검토하세요.

## 두 기준일 비교

```sh
python safety_log.py examples/sample.csv --as-of 2026-11-10 --compare-to 2026-11-03
```

`--compare-to`는 `--as-of`보다 이른 날짜여야 합니다. `--as-of`와 `--compare-to`는 각각 한 번만 지정할 수 있습니다. 옵션을 쓰면 기본 집계에 `comparison`을 추가합니다. `previous`는 이전 기준일 집계이고, `delta`는 전체 및 항목별로 **현재 − 이전**을 계산한 값입니다. 한쪽에 없는 항목은 차이를 계산할 때만 0으로 봅니다.

이 차이는 같은 CSV로 재구성한 두 시점의 조치 현황 차이이며, 그 사이 새로 발견하거나 처리한 건수가 아닙니다. 조치기한이 수정됐다면 CSV에 기록된 기한을 두 시점에 모두 적용합니다. 옵션을 생략하면 기존 출력이 유지됩니다.

유효한 헤더만 있고 데이터 행이 없는 CSV는 기존 형식대로 0을 출력하되, 별도로 표준 오류에 `No observation rows supplied.`를 표시합니다(헤더 자체가 없는 0바이트·BOM 단독 파일은 헤더 오류로 중단됩니다). 입력 행은 있으나 기준일 이후라 모두 제외됐을 때는 이 안내가 나오지 않습니다. 어느 경우든 0은 현장 위험이 없다는 뜻이 아닙니다.

## 개인정보 보호

신뢰할 수 있는 변경되지 않는 로컬 폴더에 복사한 일반 파일만 입력으로 사용하세요. 직접 UNC/장치 경로, Windows 드라이브·루트 상대 경로, 부모 경로 성분(`..`), 모호한 확장 경로·대체 데이터 스트림, 원격 링크 대상 및 OS 메타데이터에 표시된 지원하지 않는 reparse point(일부 볼륨 마운트 포함), 링크 검사 오류를 거부합니다. 정상 로컬 심볼릭 링크와 정션은 대상 검증 후 처리합니다. 파일을 열 때 검증 시점과 파일 식별 정보를 비교하며, 식별 정보가 없으면 중단하고 읽기 크기를 제한하지만, 경로 확인과 열기는 원자적이지 않아 경로가 실행 중 교체되는 환경이나 OS 매핑 네트워크 드라이브·클라우드 동기화 폴더를 완전히 차단할 수 없습니다. 이 도구는 보안 샌드박스가 아닙니다. CLI 실행 결과와 처리된 오류에는 원본 ID·경로·행 데이터·잘못된 인자를 넣지 않습니다. 라이브러리 함수 직접 호출 시 OS 예외는 경로를 포함할 수 있으므로 오류를 그대로 공개하지 마세요. 오류에는 헤더 또는 줄 번호와 정해진 메시지만 표시합니다(파일·인코딩·구조 오류는 위치 없는 공통 메시지). 이 도구는 자유 입력값에 담긴 개인정보를 판별하거나 지워 주지 않습니다. 익명 예시만 저장소에 넣고 원본 CSV, 출력 파일, 로그와 화면 캡처는 공유하지 마세요. 소규모 현장은 집계만으로도 추정이 가능하므로 공유 전 검토하세요.

## 개선 제안

입력 오류나 필요한 기능을 제안할 때는 재현 가능한 **가상 CSV**, 실행 명령, 예상한 결과를 적어 주세요. 소속 회사 자료, 실제 점검표, 이름·현장명·사진은 첨부하지 마세요.

---

An offline checker for anonymized safety observation CSV files (UTF-8 / CSV UTF-8, up to 8 MiB per file and 65,536 characters per field). It validates data and outputs as-of-date counts of open and closed actions, including separate `overdue` and `no_due` counts for open actions. Run the commands above with Python 3.9+. A row observed on or before the reporting date that closes after the reporting date is counted as open on that date; rows observed after the reporting date are excluded. Use `--compare-to YYYY-MM-DD` (each date flag at most once) for an earlier snapshot and current-minus-earlier differences, not counts of events during the interval. If due dates changed, both snapshots use the dates present in the CSV. A valid header-only CSV outputs zero counts and prints `No observation rows supplied.` to stderr (0-byte and BOM-only files fail header validation), while rows excluded only because they are after the reporting date do not print that notice. At most 100 row errors are retained; an additional row error stops validation. CLI outputs and handled error messages do not echo raw IDs, CSV values, file paths, or invalid CLI arguments (encoding/CSV-syntax errors show a fixed message without line numbers unless earlier row errors were already parsed). Use an ordinary file copied to a trusted, stable local directory. Direct UNC/device paths, Windows root-relative or drive-relative paths, parent traversal components, ambiguous extended paths and alternate data streams, remote link targets, unsupported reparse tags exposed by OS metadata, and link inspection failures are rejected. Local links and junctions are checked before traversal; file identity and read size are checked before reading; unavailable identities are rejected. Checks and open are not atomic and cannot reliably stop concurrent path replacement or distinguish mapped network drives and cloud-synced folders. This is not a security sandbox. Direct use of the library API can raise OS exceptions containing paths; do not share raw exceptions. Please file reports with synthetic data only. This tool is not a compliance assessment or a substitute for corrective-action verification.

License: 0BSD.
