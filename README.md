# Safety Log Check

현장에서 기록한 **익명 안전점검 CSV**를 검사하고, 기준일 현재 열린 조치·완료·기한 초과·조치기한 미지정 건수를 항목별로 집계합니다. Python 3.9+에서 별도 설치나 업로드 없이 실행됩니다. 초기 버전이며 법정 문서나 위험성평가·시정조치 확인을 대체하지 않습니다.

```sh
python safety_log.py examples/sample.csv --as-of 2026-11-10
python -m unittest -v
```

Windows에서 `python`이 동작하지 않으면 `py`를 써보세요. 샘플 결과는 미완료 2건, 완료 1건이며, 미완료 중 기한 초과는 1건, 조치기한 미지정은 0건입니다.

| 열 | 입력 |
|---|---|
| id | 익명 점검번호 (예: OBS-001). 이름이나 사번 금지 |
| observed_on | 발견일 (YYYY-MM-DD, 필수) |
| category | fall / electrical / lifting / fire / traffic / other |
| status | open / closed |
| due_on | 조치기한 (YYYY-MM-DD, 없으면 빈칸) |
| closed_on | 완료일 (closed일 때 날짜 필수, open은 빈칸) |

UTF-8 CSV만 받으며, 엑셀의 'CSV UTF-8'도 지원합니다. 추가 열, 중복 ID, 맞지 않는 날짜는 줄 번호를 표시하고 집계를 중단합니다. 기준일이 조치기한과 같으면 초과가 아닙니다. 미완료 건의 조치기한이 비어 있으면 `no_due`에 포함하고, 기한 초과로 세지 않습니다. `no_due`와 `overdue`는 `open`에 포함되는 건수입니다. 기준일 뒤 발견 건은 집계에서 빼고, 기준일 뒤 완료된 건은 기준일 기준 미완료로 셉니다. 조치가 재개된 이력이 있는 경우를 복원하지는 않습니다. 출력은 집계만 담지만, 소수 건의 집계도 공개 전에 검토하세요.

## 개인정보 보호

입력 파일은 로컬에서만 읽고, 실행 결과에는 원본 ID·경로·행 데이터를 넣지 않습니다. 오류에는 줄 번호와 정해진 메시지만 표시합니다. 이 도구는 자유 입력값에 담긴 개인정보를 판별하거나 지워 주지 않습니다. 익명 예시만 저장소에 넣고 원본 CSV, 출력 파일, 로그와 화면 캡처는 공유하지 마세요. 소규모 현장은 집계만으로도 추정이 가능하므로 공유 전 검토하세요.

## 개선 제안

입력 오류나 필요한 기능을 제안할 때는 재현 가능한 **가상 CSV**, 실행 명령, 예상한 결과를 적어 주세요. 소속 회사 자료, 실제 점검표, 이름·현장명·사진은 첨부하지 마세요.

---

An offline checker for anonymized safety observation CSV files. It validates data and outputs as-of-date counts of open and closed actions, including separate `overdue` and `no_due` counts for open actions. Run the commands above with Python 3.9+. A row that closes after the reporting date is counted as open on that date. Please file reports with synthetic data only. This tool is not a compliance assessment or a substitute for corrective-action verification.

License: 0BSD.
