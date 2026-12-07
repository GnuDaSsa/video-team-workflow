# 미디어·QC·4K 게이트 상세

AGENTS.md §3–§4의 소유 참조. 기존 조항 번호를 보존한다. 레일은 클립 납품까지이며 후반 하네스는 별도 승인 편집 작업용이다.

## 3. 미디어 (요약)

- 실제 미디어는 프로젝트 `media/` 아래에만 둔다(`01_sources … 07_videos_approved … 09_final … 90_work … 99_archive`). `lanes/<lane>/`에는 메타데이터만 둔다.
- `asset_registry.sqlite`가 `asset_id`·hash·경로·provenance를 관리한다. 생성 직후 후보로 등록하고 QC PASS/WARN_PASS 뒤에만 `promote`한다.
- 이 규칙을 어긴 상태(`media/` 밖 미디어, 미등록, hash 불일치, 승인 자산이 후보에 잔존, 하류 입력 누락)는 consuming lane(image_qc, seedance, seedance_qc, package)을 `MEDIA_HARD_GATE`로 막으며 `--force`로 우회할 수 없다. `python3 runtime/scripts/media_registry.py audit --project <p>`가 통과해야 한다.
- 중간 파일(staging 복사, 실패·미선택 후보, 중복)은 registry로 확인된 경우에만 `90_work`로 옮기고 24시간 뒤 휴지통으로 보낸다. 원본·승인 자산·잠긴 음악·패키지·`preprod/` 잠금·QC 기록은 자동 정리하지 않는다. 영구 삭제 금지, 별도 정리 daemon 금지(허용된 dispatch가 동기적으로 처리).

## 4. 제작·QC 게이트

- 음악 우선: 구조·박·프레이즈를 분석한 뒤 컷 타이밍을 잠근다. 반복 인물은 모델시트가 승인·등록·첨부되기 전 production frame을 만들지 않는다.
- 원본 still·스틸 줌 대체 컷은 납품하지 않는다. 승인된 생성 클립만 쓴다.
- 가편·미리보기도 각 블록용으로 생성된 클립만 그 블록 자리에 쓴다. 없거나 바뀐 장면을 다른 블록 클립 조각으로 메우는 자리표시 몽타주는 만들지 않는다(사용자 11-14 "있는거로 어거지로 편집하는 관성은 없애라"). 빈 자리는 기획에 블록으로 추가해 생성하고, 그동안 가편에서는 검은 화면으로 비운다.
- QC는 해부학, 손·물체, 인물 소실, 정체성, 시선, 옷 글자, crop drift, 반복 샷, jitter, freeze, 1-frame flash, 자막 겹침을 확인한다. 실패 클립은 재생성·교체한다(편집으로 숨기지 않음).
- 실제 파일 경로·크기와, 영상/음악이면 duration·codec을 확인하기 전 완료로 표시하지 않는다. 상태·프롬프트·계획만으로 완료를 주장하지 않는다.
- **4K 진입 전 720p·팩트·파형 싱크 잠금 (`wiki/concepts/public-promo-4k-post-production-playbook.md`):** 공공·홍보 영상은 공식 사업명·수치·대본·720p 프록시·최종 오디오를 완전 승인받은 뒤 4K 마스터를 1회 인코딩한다. 자막 보이스 싱크는 Whisper 어절 시각 단독 신뢰를 금지하고 파형 RMS(`10ms` 창, `-42 dBFS`, `>=30ms` 유지) 실측 발화 시작으로 `min_lead >= 0`을 검증하며, 25fps AI 생성 클립은 타임라인 투입 전 복제 프레임을 검출·제거한다.
- **국소 수정·디스크 롤링 정리:** 4K 단계의 국소 수정(`<5%` 프레임)은 전체 재인코딩 대신 GOP 경계 세그먼트 패치를 우선하며, 새 4K 판이 QC를 통과하면 직전 4K 및 구버전 중간 캐시를 즉시 `~/.Trash`로 정리하고 프로젝트 종료 시 외장 SSD MD5 아카이브 후 정리한다(원본 소스·최종본 보존, 영구 삭제 금지).
- Package는 `seedance_qc` PASS 뒤 승인 클립을 이야기 순서대로 `media/09_final_최종본/<project>_package/`에 모으고(`clip_order.csv/json` 포함) registry에 `--kind package`로 등록한다. 자르기·리타이밍·master 조립은 하지 않는다.


### 결정론적 하네스 사용

Python 3.9 표준 라이브러리만 필요하다. 오디오 PCM16/24/float32 WAV는 자체 디코드하며 지원하지 않는 형식만 선택적으로 ffmpeg를 사용한다. 영상 파일 검사만 ffprobe/ffmpeg가 필요하다. 이 검사들은 청음·영상 QC 또는 사용자 승인을 대신하지 않는다.

| 검사 | 명령 |
|---|---|
| 파형·자막·앞/끝말·전사 태그 | `python3 runtime/scripts/audio_sync_harness.py check --wav <WAV> --fps 24 --manifest-json <JSON> --transcript "<실제 전사>"` |
| 무음 휴지·영교차 후보 | `python3 runtime/scripts/audio_sync_harness.py find-pauses --wav <WAV>` |
| 복제 프레임·고유 인덱스 | `python3 runtime/scripts/clip_cadence_check.py <VIDEO> --fps-target 24` |
| Pre-4K 승인 체크 | `python3 runtime/scripts/post_4k_gate.py check --checklist-json <JSON>` |
| 중간물 정리 계획 | `python3 runtime/scripts/post_4k_gate.py sweep --root <DIR> --keep <최종4K> --keep <프록시> --keep <원본폴더> --dry-run` |

- 오디오 manifest는 `[{"word":"어절","start_ms":120,"manifest_ms":150}]` 또는 `{"words":[...]}`다. `start_ms`는 탐색 시작이며 다음 서로 다른 시작(선택 `end_ms` 이내)까지 실제 파형을 검사한다. RMS는 10ms/1ms, 기본 -42dBFS이며 `--noise-floor-dbfs`를 주면 해당 바닥 +12dB를 쓴다.
- `lead_f = onset_f - manifest_f`의 양수는 조기 등장이다. `min_lead`는 반대 부호(등장-발화)의 최소값으로 게이트와 일치한다. 연속 발화의 불분명한 어절 경계·30ms 이내 인접 시작은 청음 대상으로 보고하며 자동 통과하지 않는다. 전사를 주지 않았다면 태그 검사가 수행됐다고 주장하지 않는다.
- cadence의 `duplicate_indices`/`unique_indices`는 0-based 원본 프레임 인덱스다. 주기 검출에는 동일 간격의 복제 3개 이상이 필요하다. 정지 연기·의도된 hold도 검출되므로 확인 후 고유 프레임을 1:1 추출한다. CLI는 파일을 수정하거나 리타이밍하지 않는다.
- Pre-4K JSON 필수값: `proxy_720p_approved=true`, `audio_final_approved=true`, `official_terms_verified=true`, `forbidden_terms_hits=0`, `subtitle_rms_min_lead>=0`. 누락·잘못된 타입·비유한 수치는 `PRE_4K_GATE_BLOCKED`/exit 2다. 체크리스트는 승인 증거 자체를 만들지 않는다.
- sweep은 보존 목록이 필수이며 버전명(v숫자)·cache/blocks/intermediate 아래 알려진 미디어만 후보로 삼는다. 미지 파일·심볼릭 링크·원본/승인 디렉토리는 건드리지 않는다. `--apply`만 `~/.Trash/<batch>/files/`로 동일 볼륨 rename하며 복구 journal을 남긴다. 다른 볼륨은 중단한다. 추정 바이트는 후보 크기이며 Trash 이동으로 실제 여유 공간이 늘었다고 주장하지 않는다.
- 지식 선택은 기존 `knowledge-select`/ `video_knowledge_router.py`를 사용한다. `phonetic-pangram-voice-sheet`, `public-promo-4k-post-production-playbook`는 해당 단계 속성으로만 선택하며 전체 위키를 자동 주입하지 않는다.
