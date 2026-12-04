# Codex 영상팀 워크플로

Canonical source for the user's video workflow. Project/media data stays outside
this repository. Active rules are latest-only; history belongs to Git/archive.

## 실행 모델 (v5)

디렉터는 **메인 스레드**(Claude Code 또는 Codex 대화)다. 사용자 확인과 진행 판단만
하고, 각 레인은 `video-codex-runtime next`의 `default_execution`에 따라 진행한다.
**생성 2트랙 약관 준수 표준**: (1) 기본 자동/원격 경로는 **듀얼 공식 MCP(`--provider auto_mcp`: Runway MCP `runwayml` + Higgsfield MCP `higgsfield`)** 리셋 주기 우선 소진·자동 폴백(크레딧제 정밀 길이·15초 룰 없음·owner 지정 모델 필수; **Runway 이미지·음성 TTS/SFX는 항상 공식 Runway MCP 사용**), (2) 보조 로컬 수동 경로는 **`--provider runway_unlimited_manual`**(웹 자동화 0% · **15초 룰 준수** · `manual-board` 로컬 HTML 복사 보드 + 참조 PNG 폴더만 제공하고 owner가 일반 브라우저 Relaxed Mode에서 수동 실행).
단일 MCP 고정(`runway_mcp`, `higgsfield_mcp`)도 지원하며, Ego Lite(`ego_bridge.py`)는 MCP가 없는 **Suno 음악(`music`, 생성만)** 및 **Google Flow(`flow`, 명시 시)** 전용으로만 유지한다(Runway 웹 자동 클릭·업로드·`produce` 루프 전면 금지).
머신 전체 동시 실행은 브라우저 레인 최대 3 + 로컬 레인 1. 자세한 규칙은 `runtime/AGENTS.md`.

`Director → Music Lock → Planner → Image → Image QC → Seedance prompting →
Seedance production → Seedance QC → Package`

- 편집(Editor/CapCut) lane은 퇴역했다. Package는 QC 승인 클립을 순서대로 납품한다.
- No-I2V(기본)는 새 팀이 아니라 컷별 시작프레임 없이 재사용 reference만 쓰는 생성 모드.
- 프로젝트별 media/registry와 승인/제출 안전은 `runtime/AGENTS.md`가 소유한다.

## 권위

| 범위 | 단일 소유자 |
|---|---|
| 레일·승인·미디어·입력 게이트 | `runtime/AGENTS.md` + runtime code |
| Seedance 2.0 / 기본 | `codex-skills/seedance-prompt-en/` |
| 사용자가 명시한 Seedance 2.5 | `codex-skills/seedance25-prompt-en/` |
| 공통 프롬프트 검토 | `seedance-prompt-en/prompt-review.md` |
| Aside exact-session 실행 | `seedance-prompt-en/aside-operator.md` + shared helper |
| 스폰 승인 | `team-policies/subagent_approval_gate_20260721.md` |
| 이야기·연출 품질, P0 컨셉·P1 style bible 작성법 (편집 제외) | `codex-skills/videodirector/` |
| 프리프로덕션 단계 파일·잠금·선반 | `runtime/scripts/preprod.py` + `runtime/templates/preprod/` |

## 배포와 검증

```bash
python3 -m unittest discover -s runtime/tests -v
python3 tools/video_release.py freeze       # 검토 완료된 source hash 고정
./tools/deploy_skills_to_codex.sh --preflight # 안전한 적용 가능 여부; parity 아님
# 검토한 변경만 commit/push 후, 활성 제작 owner가 없을 때:
./tools/deploy_skills_to_codex.sh
./tools/deploy_skills_to_codex.sh --check     # source + live hash / 퇴역 경로 엄격 검사
```

이 릴리스는 명시된 세 skill(Seedance 2.0/2.5, videodirector), runtime scripts/
templates, 표준 reference, global/policy만 관리한다. 다른 음악/코딩 skill 및
무관한 사용자 파일은 동기화하지 않는다. 알 수 없는 live skill 파일은 삭제하지
않고 조정 필요로 중단한다. 기존 파일/퇴역 경로는 `~/.codex/archive/`에 먼저
보관한다. 덮어쓴 파일 hash가 다르면 성공으로 보고하지 않는다.

기존 pack 읽기 전용 감사:

```bash
python3 tools/shadow_prompt_audit.py --root '<prepared shelf>' > /tmp/shadow-audit.json
```

`ATTESTED` 과거 표시만으로 신규 제출하지 않는다. 현재 validator에서 FAIL이면
아직 제출하지 않은 pack을 저작 단계로 되돌린다. 제출된 job/media/history는
고치거나 자동 재승인하지 않는다.

## 검증의 한계

코드·해시·프롬프트 검사는 영상 품질 PASS가 아니다. 실제 생성 후 전 구간 재생,
identity/physics/temporal QC가 따로 필요하다.
릴리스 범위와 증거: `docs/releases/2026-09-06/`.

포함하지 않는 것: 프로젝트 폴더, 영상/음원, 세션 URL/계정 상태,
비밀정보, 개인 제출 양식. 별도 에이전트/스케줄러/브라우저 루프는 만들지 않는다.
