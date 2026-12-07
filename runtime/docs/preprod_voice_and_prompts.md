# 프리프로덕션·보이스·프롬프트 상세

AGENTS.md §2의 소유 참조. 기존 조항 번호를 보존한다. 현재 단계만 읽는다.

### 1.0s 새 프로젝트 시작 (매번 이 순서)

1. 새 영상 요청 = 새 대화 하나 = 그 프로젝트의 디렉터. 다른 프로젝트 대화에서 이어 시작하지 않는다.
2. `video-codex-runtime init --slug <영문-slug> --brief "<요청 원문>" [--provider auto_mcp|runway_mcp|higgsfield_mcp|runway_unlimited_manual] [--mode ...] --author claude`. 기본 생성 경로는 `--provider auto_mcp`이며, 작성 모드는 **항상 claude이며 묻지 않는다**(사용자 2026-11-23 "프롬프팅 모드는 무조건 클로드가 하도록 하자 선택없이"). codex는 사용자가 그 프로젝트에서 직접 요청할 때만 `author set-mode`로 바꾼다.
3. P0·P1은 디렉터가 이 대화에서 한다(`runtime/templates/director.md`): 컨셉 3안 → 사용자 선택 → 잠금, 스타일 바이블 → 잠금.
4. 이후 `next`의 `default_execution`을 반복한다.

### 1.1 사용자 확인 지점 (정확히 이것뿐)

P0 컨셉 선택, P2 콘티 승인(이미지 가이드 요약 포함), P4 선반 릴리스 1회, 그리고 세션이 돌려준 `NEEDS_USER`(및 생성 모델 미지정 시 owner 모델 지정 확인). 그 외 단계 전환·다음 컷마다 “진행할까요?”를 묻지 않는다. Suno 음악은 생성까지만 하고 다운로드·평가·선정은 하지 않는다(`music-director/SKILL.md`). 결제·로그인·공개 게시·외부 제출·개인정보·비가역 삭제 gate는 이 승인으로 풀리지 않는다.

### 1.2 입력 증거

음악 잠금·Planner 입력·블록맵 증거는 코드 게이트가 강제하며 `--force`로 우회할 수 없다. 사용자가 해당 프로젝트에서 음악 없이 이미지·영상 먼저를 명시했을 때만 `visual_only_no_audio` 예외(`docs/visual_only_authorization.md`)로 Planner에 진입하고 패키지는 `VISUAL_ASSETS_ONLY_NO_MUSIC`으로 표시한다. 무음 WAV·`LOCKED` 위조 금지. Suno 생성 직후는 `PENDING_USER_AUDIO`로 멈춘다.

### 1.3 생성 모드

- 기본 `no_i2v_reference_native`: 컷별 스타일프레임/시작프레임/키프레임을 만들거나 올리지 않는다. 재사용 identity/environment 참조만 최소로 쓰고(충분하면 신규 이미지 0개) 컷 구도·동작·시간 진행은 영상 프롬프트가 담당한다.
- `standard_i2v`는 사용자가 명시 요청할 때만: 컷마다 source/styleframe을 만들고 QC해 입력으로 쓴다.
- 진행 중 `No-I2V` 호출은 미제출 블록만 전환한다. 제출된 job·media는 보존한다.

### 1.5 모델

디렉터(메인)를 뺀 모든 레인은 `gpt-6.1-terra`/`high`로 고정한다(`model_routing.py`, 사용자 2026-11-18 "시댄스는 아스트라 쓰지마 테라하이정도면됨"). 사용자 Codex 기본 모델을 물려받지 않는다. `~/.codex/config.toml`은 건드리지 않는다. 승인형 Astra child와 `author_handoff.py`는 사용자가 spawn을 명시 승인한 경우의 호환 경로이며 `claude` 저작 모드가 대체한다. 일반 “영상팀 실행”은 spawn 승인이 아니다.

## 2. 프리프로덕션과 프롬프트 소유권

### 2.1 단계표 (`preprod/PREPROD_V1`, `video-codex-runtime preprod <cmd>`)

| 단계 | lane | 파일 | 잠금 |
|---|---|---|---|
| P0 컨셉 | director | `preprod/00_concept/` 3안 → `concept_lock.json` | 사용자 선택 인용 |
| P1 이미지 가이드 | director | `preprod/01_bible/style_bible.json` | lane 검증 |
| P2 콘티 | planner | `preprod/02_storyboard/storyboard.json` (숏마다 `copy_line` 근거 대사, 인서트는 "(insert)") | 사용자 승인 인용 |
| P3 이미지 | image_creator · image_qc | `preprod/03_image_prompts/<REF>.prompt.txt`, `image_plan.json` | 모든 ref 승인 등록 |
| P4 영상 프롬프트 | seedance(prompting) | `preprod/04_shelf/<BLOCK>/` | `shelf-lock` + 사용자 `shelf-release` 1회 |
| P5 제작 | seedance(production) | 선반만 소비 | `shelf-verify` 통과 |

- 모든 창작 결정은 `preprod/` 밖에 만들지 않는다. 개정은 같은 파일을 고쳐 재잠금하며 이전본은 `_superseded/`로 간다. 상류가 잠금 뒤 바뀌면 그 단계와 하류가 `STALE`이 되어 gate가 닫힌다. 제작 중 수정 요청은 소유 단계로 돌아가 재잠금·재릴리스한다. 제작 단계에서 프롬프트를 쓰거나 고치거나 줄이지 않는다.
- P2 잠금이 `multi_reference_block_map.json`, `video_attributes.json`을 생성한다. 손으로 쓰지 않는다.
- **shelf 잠금**은 블록이 실제로 쓰는 입력(해당 storyboard 블록, generation, 바이블 style/identity/forbidden, 콘셉트 화면비)에 묶인다. 다른 블록만 바뀐 storyboard 재잠금은 이 블록의 shelf를 무효화하지 않는다.

### 2.2 저작 모드 (프로젝트 시작 때 한 번)

- `claude`: Claude Code가 `video-codex-runtime author run --stage concept-options|concept-lock|bible|storyboard|image-prompts|shelf [--block B] [--feedback "<사용자 원문>"]`로 P0–P4 파일을 쓴다. Codex는 창작 파일을 직접 쓰지 않고 질문·승인·잠금·생성·QC·registry를 맡는다. 잠금은 파일이 Claude 출력과 바이트 단위로 같을 때만 통과한다.
- `codex`: 현재 Codex 세션이 직접 쓴다.
- 기록은 `author set-mode --project <p> --mode claude|codex --approval-quote "<답>"`(또는 `init --author`). 모드가 없으면 P0 잠금이 거부된다. 전환은 사용자가 요청할 때만이며 기존 잠금은 유지된다.
- **`author run`은 메인에서만** 돈다. 레인 세션 안에서는 `AUTHOR_RUN_IN_LANE`으로 거부되므로 레인은 `PARTIAL`로 피드백을 돌려준다. Claude 호출은 해당 단계 파일만 쓸 수 있다(`CLAUDE_WROTE_OUTSIDE_STAGE`).

### 2.2a 화면 속 글자 = 빈 면 (이미지·영상 공통)

모니터·휴대폰·문서·서류·간판·명패·현수막·UI·칠판 등 글자가 들어갈 면은 이미지·영상 생성에서 **완전히 빈 면**(무지 종이, 빛만 나는 빈 화면, 무지 판)으로 만든다. 글자·숫자·기호·가짜 UI를 생성하지 않는다. 그 면에 보일 내용은 편집 단계에서 모션그래픽으로 얹는다. 프롬프트에는 빈 면을 명시하고, 블록/ref 문서에 '모션그래픽 얹을 자리'(컷·면·들어갈 내용)를 적는다. 사용자 2026-11-24: "텍스트 나오는 부분이 … 그런거는 블랭크로 나오게 하고 나중에 모션그래픽으로 얹는다 … 이미지도 동일".

### 2.3 이미지 (및 Runway 음성 TTS/SFX = 공식 MCP 전용)

Image Creator가 `image-prompt` 스킬 구조로 **영어** 프롬프트를 쓴다. **이미지 생성(및 Runway 음성 TTS/SFX 생성)은 항상 공식 MCP**를 사용한다(owner 2026-12-05: "런웨이에서 그 이미지나 음성 생성시에는 mcp 써주고 이외는 기존 방식 유지" — 기본 `auto_mcp` 듀얼 MCP 리셋 주기 우선 라우팅, `runway_unlimited_manual` 프로젝트에서도 P3 이미지와 Runway 음성은 **공식 Runway MCP `runwayml`** 사용; **모델은 owner 지정 필수, 프로바이더·모델 간 임의 비교 생성 금지**). 실제 건물·장비·차량·로봇은 기사·공식·설계사·Commons 실사진을 `source_photos[]`로 준비하고, 선택된 MCP에 맞춰 참조를 첨부한다(Higgsfield MCP는 `media_import_url` 업로드 ID 사용, Runway MCP는 승인 참조 URL/자산 전달). 생성된 후보 이미지는 `media/04_images_candidates_이미지후보/`에 `media_registry.py ingest --provider <runway_mcp|higgsfield_mcp>:<model>`로 등록하고 `record-mcp-output --provider <runway_mcp|higgsfield_mcp>`로 기록한 뒤 Image QC를 거쳐 `promote`한다. 내장 `image_gen`은 사용자가 명시 요청할 때만 쓴다. 한 reference = 한 프롬프트 = 한 이미지(grid/contact sheet 금지). 반복 인물은 승인된 모델시트를 먼저 만들어 참조로 붙인다(`runtime/references/character_sheet_prompt_standard.md`). 참조 누락을 무참조 생성이나 임의 API로 바꾸지 않는다. 장소 참조에는 소품·종이 여백을 넣지 않는다.

### 2.3b 나레이션·보이스 시트 (Phonetic Pangram & Voice Sheet)

나레이션·보이스 클론·반복 발화 캐릭터 립싱크는 `~/wiki/concepts/phonetic-pangram-voice-sheet.md`(자동 라우터 `phonetic-pangram-voice-sheet`)를 따른다.
- **3경로 적용(과잉 적용 금지):** ① **외부 VO(`eleven_v4` 등)**는 한국어 음성 팬그램 + 2~3감정 사전 오디션(1~2크레딧)으로 보이스를 고정한 뒤 **연결 절 1테이크 통녹음(`[pause]` 영교차 분할)**·인접 줄 `previousText`/`nextText`·감정 태그 단일 테이크(무태그/유태그 비교 금지)·복합 외래어 명사구 붙여쓰기(`디지털트윈`) 적용, ② **보이스 클론(IVC/PVC·Qwen3-TTS)**은 한국어 음성 팬그램 + 5감정(차분·밝음·따뜻·속삭임·단호) 45~90초 클린 WAV(48kHz 24-bit)를 마스터 Voice Sheet로 1회 고정(Qwen3-TTS는 15~30초 핵심 구간 + `ref_text`, 본 대사 영어 태그 제거), ③ **반복 발화 립싱크(Seedance 2.5 등)**는 승인 3분할 캐릭터 시트 + Voice Sheet 오디오(`@AudioN`)를 결합(1회성 조연·화면 밖 VO 제외).
- **필수 자동 검증 하네스:** 48kHz WAV 디코드 0, 영어 감정 태그 누출 0, 앞/끝말 잘림(`<= -35 dB` 감쇠) 통과, **파형 RMS(`10ms` 창, `-42 dBFS`, `>= 30ms` 유지) 실측 발화 시작 기준 자막 싱크(`f = ceil(onset_s * fps)`, `min_lead >= 0`)**, 다절 삭제 시 `>= 250ms` 무음 휴지(`-48~-53 dB`) 제로크로싱+12~15ms 페이드인 0크레딧 슬라이스.

### 2.4 영상 프롬프트 (Seedance / 듀얼 MCP / 수동 보드)

- 모델 입력은 **영어만**. `preprod shelf-check`가 기계 검사한다(영어·NFC, 10000자 이하 — `auto_mcp`/`higgsfield_mcp`는 6,500자 권장 가이드 초과 시 advisory lint 경고, 첫 줄 `N seconds, ...`, `Shot k (a-bs):`, 숏별 shot size·angle·camera move·must-include, STYLE·IDENTITY 원문, `@ImageN`이 refs와 일치). 이어서 `prompt_packet_utils.attest` 통과 시 잠긴다. 규격 본문은 선택된 버전 스킬이 소유한다. 한 블록에서 두 버전을 함께 읽지 않는다. Higgsfield MAGI-2 제출 시에만 선반 파일은 그대로 두고 MCP 호출 payload에서 `@ImageN`을 `Image N`으로 어댑트한다.
- `prompt_lint`가 사용자 거절 패턴(매끈 피부, 글자 생기는 소품, 화면 내용 묘사, 콧줄 문구, 외국 사무실, START_FRAME, 요청 없는 화면 글자, 장소 참조 소품·종이 여백, 과한 액션, 억지 메타포)을 `shelf-check`/`check`와 Claude 저작 프롬프트에서 경고한다. 의도된 예외는 블록 `lint_allow`로만 둔다. 장면은 `copy_line` 대사를 그대로 따른다.
- 선반 작성 전 `knowledge-select`가 속성 기반으로 위키 발췌를 고른다(전체 위키 읽기 금지, 상세는 `--help`).
