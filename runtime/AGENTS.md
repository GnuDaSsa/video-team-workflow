# 영상팀 런타임 규칙 — v5 경량 인덱스

## 0. 권위와 범위

| 순위 | 소유 문서 | 범위 |
|---|---|---|
| 1 | 이 인덱스 + 아래 주제별 소유 문서 | 레일·생성 경로·예산·미디어·게이트·안전 |
| 2 | `~/.codex/skills/seedance25-prompt-en/`(2.5 기본), 명시적 2.0만 `seedance-prompt-en/` | 선택한 한 버전의 프롬프트 규격 |
| 3 | `~/.codex/video-team-policies/` | 스폰 승인·비-MCP 브라우저 정책 |
| 4 | `videodirector` | 이야기·연출·품질, 실행 절차 아님 |

본문은 주제별 문서 한 곳만 소유한다. 필요한 단계 문서만 읽고 프로젝트에 규칙을 복제하지 않는다. 예외는 `docs/project_overrides.md`에 조항 번호로 기록한다. 새 init 프로젝트에 적용하며 기존 프로젝트는 요청 없이 이관하지 않는다(`preprod/` 없으면 legacy v4, 기존 `higgsfield_mcp` 호환, 퇴역 필드는 읽기 시 `auto_mcp` 정규화). No-I2V는 같은 레일의 생성 모드다. Editor/CapCut lane은 퇴역했고 승인 클립 납품까지가 레일이다. 명령 원본은 CLI `--help`다.

## 1. 핵심 불변 규칙

- 레일: `director → music → planner → image_creator_01 → image_creator_02 → image_qc → seedance → seedance_qc → package`.
- 디렉터=메인 대화. `video-codex-runtime next --project <p>`의 `default_execution`을 우선한다. `stage_context`는 필요한 문서/검사 안내일 뿐 승인·실행을 바꾸지 않는다. 레인 결과는 `session_result.json`만 읽는다.
- 새 요청은 새 대화에서 `init --slug <slug> --brief "<원문>" --author claude` → 메인 P0 컨셉 3안·선택·잠금 → P1 바이블·잠금 → `next`. 작성 모드는 항상 `claude`, 사용자가 해당 프로젝트에서 직접 요청해야 `codex` 전환. 상세 시작 순서 §1.0s는 프리프로덕션 문서에 있다.
- **프로바이더 기본값은 `auto_mcp`**: Runway MCP(`runway_mcp`)+Higgsfield MCP(`higgsfield_mcp`). `mcp_credit_cycles.json`/`mcp-cycles`의 빠른 리셋 우선·소진 시 폴백, 양쪽 소진은 `MCP_CREDITS_EXHAUSTED`. owner 지정 모델만 사용한다.
- MCP는 장면 최적 길이(15초 묶음 없음). 명시적 `runway_unlimited_manual`만 `manual-board`/15초 룰/owner 수동 실행이다. Runway 웹 자동 클릭·업로드·폴링은 금지다. Runway 이미지·음성은 항상 공식 Runway MCP. 참조 `media_import_url` 등 프로바이더별 절차는 트랙 문서에 있다.
- 사용자 확인은 **P0 선택, P2 콘티 승인, P4 선반 릴리스 1회, NEEDS_USER**(모델 미지정 확인 포함)뿐이다. 안전 승인은 별개다. Suno는 생성까지만, `PENDING_USER_AUDIO`에서 사용자 오디오를 기다린다.
- 머신 전체 **비-MCP 브라우저 3 + 로컬/MCP 1**, 같은 프로젝트·레인은 하나. 비-MCP는 Suno·명시적 Google Flow만 ego lite/자기 Space/`ego_bridge.py`. MCP/수동 보드는 브라우저 HOLD와 별개다. 레인 안 새 agent·scheduler·watcher·브라우저 루프 금지.
- 디렉터 외 레인은 `gpt-6.1-terra`/`high`; 사용자 Codex 모델을 상속하거나 `~/.codex/config.toml`을 수정하지 않는다. 세션 상시 승인은 runtime `session_policy.json`뿐이다.
- 기본 `no_i2v_reference_native`: 최소 identity/environment 참조, 컷별 시작프레임 없음. `standard_i2v`는 명시 요청만. 음악·입력·미디어 게이트는 `--force` 우회 금지.
- 명시적 Flow는 `flow_malfoy_composite`(추가 “말포이식” 호출 불필요). `next`/dispatch/attest는 Flow 실행
  어댑터가 아니다. 기존 HOLD 보존; 상세 §1.6은 트랙 문서.
- 진행 프로젝트 `~/Documents/Codex/vt-local/`, 별도 편집물 `~/Documents/Codex/edits/<slug>/`, 종료 후 `archive`로 SSD·재개는 `unarchive`. SSD 장애로 진행 작업을 멈추지 않는다.

## 2. 단계·도구 포인터

경로는 저장소/설치 runtime 루트 기준이며, 기존 조항 번호는 상세 문서에 보존한다.

| 현재 단계 | 소유 문서 | 도구 |
|---|---|---|
| P0–P4, 시작 §1.0s, 저작·빈 면·이미지·보이스 §2.1–2.4 | [runtime/docs/preprod_voice_and_prompts.md](runtime/docs/preprod_voice_and_prompts.md) | `author run`, `preprod`, `prompt_lint`, `knowledge-select` |
| P3/P5 MCP·수동 보드, 길이 §1.4, Flow·HOLD §1.6/2.5 | [runtime/docs/tracks_mcp_and_manual.md](runtime/docs/tracks_mcp_and_manual.md) | `mcp-cycles`, `manual-board`, `record-mcp-output`, `record-manual-output` |

## 3. 미디어·QC 포인터

| 단계 | 소유 문서 | 검사 |
|---|---|---|
| registry·MEDIA_HARD_GATE·seedance_qc·package §3–4 | [runtime/docs/media_qc_and_4k_gates.md](runtime/docs/media_qc_and_4k_gates.md) | `runtime/scripts/media_registry.py audit` |
| 발화·자막·무음 휴지 | 위 QC 문서 | `runtime/scripts/audio_sync_harness.py` |
| 복제 프레임·고유 인덱스 | 위 QC 문서 | `runtime/scripts/clip_cadence_check.py` |

실제 파일·크기·duration/codec·QC 증거 없이 완료를 주장하지 않는다. 하네스는 청음·시각 QC를 대신하지 않는다.

## 4. 후반·지식 포인터

| 조건 | 소유 문서/하네스 |
|---|---|
| Pre-4K 잠금·스마트 세그먼트 패치·Trash 롤링 | 위 QC 문서 / `runtime/scripts/post_4k_gate.py` |
| 보이스 시트 지식 | `~/wiki/concepts/phonetic-pangram-voice-sheet.md` |
| 4K 후반 지식 | `~/wiki/concepts/public-promo-4k-post-production-playbook.md` |
| 속성 기반 위키 선택 | `runtime/scripts/video_knowledge_router.py` / `knowledge-select`; 전체 위키 읽기 금지 |

## 5. 안전과 스폰 제한

- 공개 upload/publish, 공모전·정부 form 제출, email send, 개인정보 form submit, payment, password/2FA, 영구 삭제는 명시적 사용자 승인이 필요하다.
- 별도 agent/lane/subagent/browser loop를 만들려면 현재 대화에서 역할·목적·산출물을 명시해 승인받아야 한다(레인 세션 상시 승인 제외).
- 자동 복구 가능한 문제는 소유 문서의 복구 사다리를 끝까지 수행하고, 사람·외부 상태가 필요한 문제만 정확한 사용자 행동과 함께 BLOCKED한다.
- 사용자가 "지침 반영/워크플로우 개선"을 요청하면 프로젝트 한정 예외가 아닌 한 `video-team-workflow` 원본을 수정·검증·배포한다(`docs/video-feedback-promotion-protocol.md`).

<!-- codex-harness-kit:bridge:start -->
## Codex Harness Activation

This repository uses `codex-harness-kit`.

Keep the existing instructions in this file, and additionally treat `AGENTS.harness.md` as active instructions.

Before making code changes:

1. Read `docs/harness-config.json` first.
2. Use the file paths from the config `paths` object instead of assuming fixed `docs/...` paths.
3. Follow the harness workflow in `AGENTS.harness.md` together with the rest of this file.
<!-- codex-harness-kit:bridge:end -->
