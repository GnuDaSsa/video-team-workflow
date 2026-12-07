# 생성 트랙·실행 모델 상세

AGENTS.md §1의 소유 참조. 기존 조항 번호를 보존한다. 현재 단계만 읽는다.

## 1. 실행 모델

레일: `director → music → planner → image_creator_01 → image_creator_02 → image_qc → seedance → seedance_qc → package`

1. **디렉터 = 메인 스레드**(Claude Code 또는 Codex 대화). 사용자 대화·승인·진행 판단만 하고 레인 작업·로그·프롬프트·미디어를 직접 열지 않는다.
2. 다음 레인은 `video-codex-runtime next --project <p>`의 `default_execution`을 따른다: `MCP_IMAGE_PRODUCTION` / `MCP_VIDEO_PRODUCTION`(및 고정 프로바이더 `RUNWAY_MCP_*` / `HIGGSFIELD_MCP_*`)은 `mcp_routing.selected_provider`에 따라 선택된 MCP 경로로 생성·등록한다(`MCP_CYCLE_CONFIG_REQUIRED`면 리셋 일자 등록, `MCP_CREDITS_EXHAUSTED`면 차단 후 owner 확인). `RUNWAY_UNLIMITED_MANUAL_BOARD`는 `manual-board`로 로컬 수동 준비 HTML 보드만 띄워 주고 owner가 일반 브라우저에서 수동 실행·다운로드한 뒤 `record-manual-output`으로 기록한다. `DISPATCH_LANE_SESSION`은 `commands[0]`(`dispatch` 후 `wait`)을 실행하고 `lanes/<lane>/session_result.json`만 읽는다. `ASK_USER`는 `show` 파일을 보여 주고 한 번 묻고 답을 `commands`로 기록한다. `LOCK_STAGE`는 그 명령으로 잠근다. `DIRECTOR_IN_MAIN_THREAD`는 P0/P1을 이 대화에서 진행한다.
3. 각 레인은 새 Codex 세션에서 돈다. 상시 승인은 `session_policy.json`(runtime 루트)이다(레인 세션만 해당, 승인 게이트는 풀지 않음). 세션 안에서 다른 세션·agent·scheduler·watcher를 만들지 않는다. 백그라운드 daemon·cron·heartbeat·두 번째 브라우저 루프 금지. 상시 승인이 없으면 `--approved-spawn <lane>:<phase>`가 정확히 일치할 때만 실행된다.
4. **생성 경로 2트랙 약관 준수 표준 (owner 2026-12-05 최종 확정: 듀얼 MCP `auto_mcp` + 로컬 수동 보드 `runway_unlimited_manual` · 웹 자동화 0% · Runway 이미지/음성=MCP)**:
   - **Track 1 — 기본 자동/원격 경로 = 듀얼 공식 MCP (`auto_mcp` 기본, 고정 `runway_mcp` / `higgsfield_mcp`)**:
     - **`auto_mcp` (기본 자동 라우터)**: `mcp_credit_cycles.json`(전역 `/Users/gnudas/Documents/Codex/video-team-runtime/mcp_credit_cycles.json` + 프로젝트별 오버라이드)에 등록된 각 MCP의 월간 리셋 주기(`reset_day` 1~31, 짧은 달 클램핑 / `next_reset_at`)를 계산해 **다음 리셋이 더 빨리 돌아오는 MCP를 1순위**로 우선 소진한다. 1순위 크레딧이 마르거나(`remaining_credits <= min_reserve_credits` 또는 `< required_credits`) `exhausted`/`hold`이면 즉시 **2순위 MCP로 자동 폴백**한다. 양쪽 모두 소진/차단이면 **`MCP_CREDITS_EXHAUSTED`** 로 차단하며 미승인 모델 전환·무단 유료 결제를 절대 하지 않는다. 리셋일 미설정 시 `CYCLE_CONFIG_REQUIRED`로 안내하고 `video-codex-runtime mcp-cycles set|show|select`로 관리한다.
     - **`runway_mcp` (`runwayml`, `https://mcp.runwayml.com/mcp`) · `higgsfield_mcp` (`higgsfield`, `https://mcp.higgsfield.ai/mcp`)**: 양쪽 모두 크레딧제(15초 룰 없음, 장면에 최적인 정밀 길이 `>=4s`만 생성; **owner가 지정한 모델만 사용**, 프로바이더·모델 간 임의 비교 생성 절대 금지).
     - **Runway 이미지(P3) 및 음성(TTS/SFX) 생성 (owner 2026-12-05 01:08 확정)**: Runway에서 이미지나 음성(TTS/SFX)을 생성할 때는 프로젝트가 `runway_unlimited_manual`이더라도 **항상 공식 Runway MCP(`runwayml`)**를 사용한다(듀얼 MCP 리셋 주기 우선 라우팅 포함).
   - **Track 2 — 보조 로컬 수동 보드 (`runway_unlimited_manual`, 웹 자동화 0% · 15초 룰 준수)**:
     - **Runway 웹 UI 브라우저 자동화(자동 클릭·업로드·폴링·`produce` 루프)는 완전 금지·퇴역**한다(`PRODUCE_UNLIMITED_RETIRED` / `MANUAL_BOARD_ONLY`).
     - 대신 에이전트는 `video-codex-runtime manual-board --project <p>`로 **로컬 수동 준비 보드 HTML**(`lanes/seedance/manual_board.html`: 영문 프롬프트 원클릭 복사 버튼, 모델/비율/15s 길이/해상도/오디오 설정, 순서별 참조 PNG 경로, 사전 `prompt_lint` 결과)과 **참조 PNG 폴더 경로**만 제공하고, **owner가 일반 브라우저의 Runway 웹(Relaxed Mode)에서 수동 업로드·Generate 클릭·다운로드**를 실행한다(약관 준수: 1인·1기기·단일 탭·직렬 실행). 다운로드 완료 후 `media_registry.py ingest --provider runway_unlimited_manual:<model>` + `record-manual-output`으로 등록해 `seedance_qc`로 넘긴다.
   - **비-MCP 전용 브라우저 경로 = ego lite 전용**(MCP가 없는 도구에만 사용, 일반 이미지·영상 브라우저 자동화 금지):
     - **Suno 음악 (`music`)**: ego lite(`https://suno.com/create`)에서 생성까지만(다운로드·평가·선정 금지).
     - **Google Flow (`flow`)**: 사용자가 명시할 때만 ego lite(`labs.google/fx/tools/flow`).
   - 비-MCP 브라우저 레인(`music`, `flow`)은 자기 Space `vt-<프로젝트 폴더>-<lane>`에서 `runtime/scripts/ego_bridge.py`로만 조종한다(바인딩 `lanes/<lane>/browser_binding.json`, 매 호출 Space·페이지·세션 재검증). Aside·Chrome·Safari·Computer Use·osascript·네이티브 파일 선택창 금지, 사용자 소유 Space는 건드리지 않는다. 로그인·CAPTCHA·2FA는 `ego_bridge.py handoff` 후 NEEDS_USER.
5. **동시 실행(머신 전체):** 비-MCP 브라우저 레인(`music`, `flow`) 최대 3(owner 2026-11-24 "3개로", 레인마다 자기 ego Space) + 로컬/MCP 레인 1. 모든 이미지·영상 경로(`auto_mcp`·`runway_mcp`·`higgsfield_mcp`·`runway_unlimited_manual`)는 ego lite 브라우저 슬롯을 점유하지 않으며 브라우저 `PROVIDER_HOLD`의 영향을 받지 않는다. 브라우저 레인 = `music`, `flow`만 해당. 로컬 레인 = `planner`, `image_qc`, `seedance` prompting, `seedance_qc`, `package`, MCP/수동 보드 production 등. 같은 프로젝트의 같은 레인은 하나. `--parallel-browserless`는 비활성이다. 이미지 생성 worker는 활성 Image Creator가 고정한 프롬프트를 1~3개 파일 생성 프로세스로 나눌 뿐이며(수정 금지, 4개 이상 `IMAGE_WORKER_CAP_EXCEEDED`) agent가 아니다.
6. 결과가 `NEEDS_USER`면 그 질문을 사용자에게 하고 승인 인용을 기록한 뒤 같은 레인을 다시 dispatch한다. `session_result.json`의 `reason_code`: SUBMITTED, HARVESTED, SLOT_BUSY, IN_QUEUE, ACCOUNT_WARNING, PROMPT_CLEAR_FAILED, BROWSER_UNAVAILABLE(ego lite 불가; 구 `ASIDE_UNAVAILABLE`은 읽을 때 이 코드로 바뀐다), UI_STALE, ATTACH_FAILED, NEEDS_USER, OTHER.
7. `wait`는 죽은 세션을 STOPPED/DEAD_NO_RESULT로 전이시키고 pid 재사용을 감지한다. 장부(`state.json`) 손상은 `LEDGER_CORRUPT`로 중단한다.
8. **프로바이더 기본값은 `auto_mcp`다**(Runway MCP + Higgsfield MCP 리셋 주기 우선 라우팅, 영상·이미지 공통, 모델은 owner 지정 필수; 기본 영상 프롬프트 규격은 Seedance 2.5). 단일 MCP 고정(`runway_mcp`, `higgsfield_mcp`), 로컬 수동 Runway Unlimited 보드(`runway_unlimited_manual`, 웹 자동화 0%·15초 룰), Google Flow(`flow`), Grok I2V(병렬 금지)는 사용자가 해당 프로젝트에서 명시할 때만 쓴다.
9. 사용자 요청마다 새 스킬이나 AGENTS 문서를 만들거나 늘리지 않는다. 규칙 변경은 기존 위치를 고친다(최신본만, 이력은 git).
10. 진행 중 프로젝트는 내장 디스크 `~/Documents/Codex/vt-local/`, 편집물은 `~/Documents/Codex/edits/<slug>/`(프로젝트 `media/` 밖)에 둔다. 끝난 프로젝트는 `archive --project <p> [--edits <slug>]`로 SSD `/Volumes/gnudas-ssd/video-team/`에 옮기고, 다시 작업할 때는 `unarchive`로 가져온다. SSD가 막혀도 진행 중 작업은 멈추지 않는다. 규칙·`session_policy.json`·`mcp_credit_cycles.json`은 로컬 runtime 루트다.

### 1.4 생성 길이 (트랙별 분리: 크레딧 MCP 정밀 길이 vs Unlimited 수동 보드 15초 룰)

- **Track 1 — 크레딧제 듀얼 MCP (`auto_mcp` · `runway_mcp` · `higgsfield_mcp`, 기본)**: **15초 묶음 룰 없음** — 100% 품질 중심으로 그 장면에 최적인 숏 길이(모델 하한 이상: Seedance 2.5·MAGI-2·`runway:*`·`higgsfield:*` 4–30초, Seedance 2.0 5–15초)만 정밀 생성한다. `init` 시 `billing_mode=credits`, `change_policy=credits_scene_needed_duration`으로 초기화되며 P2 `storyboard` 잠금 시 각 블록 승인 길이가 `generation_duration_lock.json`에 자동 동기화된다. 기존 클립 수정은 블록 전체가 아니라 **문제 숏만** 그 길이로 짧게 재생성한다.
- **Track 2 — 로컬 수동 보드 (`runway_unlimited_manual`, Unlimited Relaxed Mode)**: **15초 룰(`15s` 기본 lock · 멀티숏 패킹)을 준수한다** (owner 2026-12-05 "언리미티드는 다시 15초 룰 준수"). `init --provider runway_unlimited_manual` 시 `billing_mode=unlimited`, `default_duration_sec=15`로 초기화되며, 15초 미만은 `lock-duration --source user:<evidence>|brief:<artifact>`로만 낮출 수 있다(`planner_revision:` 단독 불가).
- 공통: 모든 pack은 `duration_sec`을 선언하고 `prompt_packet_utils.py attest --project <p>`가 lock과 일치해야 한다. 한 장면이 최선이면 `SINGLE_CONTINUOUS_SHOT`, 인과가 맞을 때만 연속 컷을 `PLANNED_MULTI_SHOT_SOURCE`로 묶는다. 자연스러운 물건의 글자(키패드·키보드·게임 UI·줄자 등)처럼 편집·MG로 가릴 수 있거나 거슬리지 않는 것은 재생성하지 않고 사용자에게 목록으로 먼저 보인다.

### 1.6 Flow

- 사용자가 FLOW/Flow/플로우 영상 생성을 요청하면 `flow_malfoy_composite` 분기를 선택하고 `~/.codex/skills/videodirector/references/flow-malfoy-composite.md`와 `runtime/templates/flow.md`를 따른다. 추가 “말포이식” 호출이나 일반/합성형 선택 질문은 필요 없다.
- 이 분기는 지침 기반 기획·저작 라우팅이다. `next`/`dispatch`/attest/Runway helper는 Seedance 전용이며 Flow 실행
  어댑터가 아니다. Flow를 Seedance로 허위 기록하거나 게이트 통과를 가장하지 않는다. 활성 Seedance 작업을 자동 전환하지 않고 기존 HOLD를 보존한다.

### 2.5 P5 제작 — Track 1 듀얼 MCP (`auto_mcp` 기본) · Track 2 로컬 수동 보드 (`runway_unlimited_manual`)

- **Track 1 — 자동/원격 듀얼 MCP (`auto_mcp` / 고정 `runway_mcp`·`higgsfield_mcp`)**: `video-codex-runtime next --project <p>`가 `mcp-cycles select`로 현재 우선 선택된 MCP(`runway_mcp` 또는 `higgsfield_mcp`)와 폴백 대상을 계산해 `MCP_VIDEO_PRODUCTION`(고정 시 `RUNWAY_MCP_VIDEO_PRODUCTION` / `HIGGSFIELD_MCP_VIDEO_PRODUCTION`)을 안내한다. 리셋일이 비어 있으면 `MCP_CYCLE_CONFIG_REQUIRED`, 양쪽 크레딧이 모두 마르면 `MCP_CREDITS_EXHAUSTED`로 차단한다. 각 released 블록에 대해 `preprod shelf-verify` 통과 → 선택된 MCP로 참조 첨부(Higgsfield는 `media_import_url`, Runway는 승인 참조) → **owner가 지정한 모델**로 크레딧제 최적 길이만 생성(임의 비교 생성 금지, 선반 프롬프트 수정 금지; 1순위 크레딧 소진 시 `mcp-cycles set` 갱신 후 2순위 MCP로 자동 폴백) → 다운로드·`ffprobe` 검증 → `media_registry.py ingest --kind video --state candidate --provider <runway_mcp|higgsfield_mcp>:<model>` → `video-codex-runtime record-mcp-output --project <p> --block <B> --provider <runway_mcp|higgsfield_mcp> --model <model> --asset-id <AST_...> [--credits-used <N>] [--remaining-credits <N>]` → `seedance_qc`.
- **Track 2 — 로컬 수동 준비 보드 (`runway_unlimited_manual`, 웹 자동화 0% · 15초 룰 준수)**: `next`가 `RUNWAY_UNLIMITED_MANUAL_BOARD`를 반환한다. `video-codex-runtime manual-board --project <p>`로 `lanes/seedance/manual_board.html`(원클릭 복사 버튼·모델/비율/15s/해상도/오디오 설정·참조 PNG 경로·`prompt_lint` 확인)과 참조 폴더를 띄워 주면, **owner가 일반 브라우저의 Runway 웹(Relaxed Mode, 1인·1기기·단일 탭·직렬 실행)에서 수동 업로드·Generate·다운로드**한다. 다운로드 완료 후 `media_registry.py ingest --provider runway_unlimited_manual:<model>` + `video-codex-runtime record-manual-output --project <p> --block <B> --model <model> --asset-id <AST_...>`로 등록해 `seedance_qc`로 진행한다.
- **웹 브라우저 자동화 완전 금지·퇴역**: Runway 웹 UI 자동 클릭·업로드·폴링(`produce` 루프, `drive_seedance.sh`, 자동 브라우저 제출)은 완전 금지·퇴역했다(`PRODUCE_UNLIMITED_RETIRED` / `MANUAL_BOARD_ONLY`). 로그인·CAPTCHA·결제·권한·계정 제한은 자동 대기로 풀지 않는다.
- **브라우저 HOLD (비-MCP Ego Lite 전용):** 비-MCP 브라우저 레인(`music`, `flow`)에서 자동화/정지 경고가 보이면 `/Users/gnudas/Documents/Codex/video-team-runtime/PROVIDER_HOLD.json`을 기록하고 브라우저 레인 dispatch를 거부한다(MCP 및 로컬 수동 보드 경로는 영향받지 않음). 해제는 사용자가 화면에서 처리한 뒤 `video-codex-runtime hold --clear --approval-quote "<사용자 원문>"`만 가능하다. 경고 우회·탐지 회피 금지.
