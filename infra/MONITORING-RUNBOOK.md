# 운영 관측성 런북 (Deploy #127)

> 퍼블릭 리포라 실제 ID·메일은 여기 적지 않는다. 값은 SSM `/dudoong/infra/*` 에서 읽는다.

출시 전 "로그는 모이지만 숫자와 알림이 없는" 상태를 메운다.

| 무엇 | 어디 |
|---|---|
| nginx 접근 로그 한 줄 JSON (응답 시간 `rt`·업스트림 `urt`/`ust`·`trace`) | `nginx/nginx.conf` `log_format trace` (nginx 1.9.9+) |
| 모든 컨테이너 awslogs `non-blocking` + 호스트 어드민(`admin`) 로그 | `docker-compose.prod.yml`·`docker-compose.staging.yml` |
| 운영 알림 SNS `dudoong-ops-alert`, 메트릭 필터·알람, 대시보드 `dudoong-prod`, 저장 쿼리 | `infra/monitoring.yml` → 스택 `dudoong-monitoring` (서울) |
| 외부 헬스 체크 `https://dudoong.com/api/v1/examples/health` 30초 | `infra/monitoring-healthcheck.yml` → 스택 `dudoong-monitoring-healthcheck` (us-east-1) |

## 배포 순서

1. **nginx 이미지**: 이 변경이 main 에 들어간 뒤 `Nginx-v1.9.9` 태그 push → ECR `dudoong-nginx:1.9.9`
2. **compose**: 스테이징·운영 compose 의 nginx 를 `1.9.9` 로 올리는 PR 머지 → Deployment (스테이징 먼저 확인, 운영은 승인).
   awslogs 옵션(`non-blocking`, `admin` 스트림)은 compose 머지 때 컨테이너가 다시 만들어지며 적용된다
3. 스테이징에서 JSON 로그 확인 — Logs Insights, 그룹 `dudoong-staging`:
   `filter @logStream = "nginx" | fields @timestamp, status, uri, rt, urt, trace | sort @timestamp desc | limit 20`
   (`status`·`rt` 열이 채워지면 정상)
4. **스택** (관리자 프로필). 변경 세트를 만들어 보고 실행한다:

```bash
P="--profile dudoong-infra-admin"

# 서울: 알림·필터·알람·대시보드·저장 쿼리
aws cloudformation deploy --stack-name dudoong-monitoring --template-file infra/monitoring.yml \
  --region ap-northeast-2 $P --no-execute-changeset
#   → 출력된 describe-change-set 명령으로 확인 후
aws cloudformation execute-change-set --change-set-name <위 출력의 ARN> --region ap-northeast-2 $P

# us-east-1: 외부 헬스 체크 (SSM 은 리전별이라 메일을 서울에서 읽어 넘긴다)
EMAIL=$(aws ssm get-parameter --name /dudoong/infra/alert-email --region ap-northeast-2 $P --query Parameter.Value --output text)
aws cloudformation deploy --stack-name dudoong-monitoring-healthcheck --template-file infra/monitoring-healthcheck.yml \
  --region us-east-1 $P --parameter-overrides AlertEmail="$EMAIL" --no-execute-changeset

# 로그 보관 30일 → 90일. dudoong-prod 그룹은 CloudFormation 밖에서 만들어져 스택이 관리하지 않는다
aws logs put-retention-policy --log-group-name dudoong-prod --retention-in-days 90 --region ap-northeast-2 $P
```

5. **메일 구독 확인**: SNS 구독 확인 메일이 두 통 온다(서울·us-east-1, 둘 다 토픽 이름 `dudoong-ops-alert`). 각각 링크를 눌러야 알림이 간다
6. 알람 상태 확인: 콘솔 → CloudWatch → 경보. 처음 몇 분은 `데이터 부족`이 정상

스택은 nginx 보다 먼저 배포해도 된다 — 그동안 nginx JSON 필터만 맞는 줄이 없어 0 이고, 백엔드 ERROR·Hikari·EC2·RDS 알람은 바로 동작한다.

## 알람 목록

| 알람 | 조건 | 데이터 없음 |
|---|---|---|
| `dudoong-prod-nginx-5xx` | 5xx 5분 합 ≥ 10 (헬스 체크 제외) | 정상 |
| `dudoong-prod-nginx-502-504` | 502/504 1분 ≥ 5 (헬스 체크 포함) | 정상 |
| `dudoong-prod-api-latency-p95` | `/api/*` p95 > 2초, 1분 단위 5분 연속 | 정상 |
| `dudoong-prod-backend-error` | 백엔드 `[ERROR]` 5분 ≥ 5 | 정상 |
| `dudoong-prod-hikari-timeout` | `Connection is not available` ≥ 1 | 정상 |
| `dudoong-prod-ec2-system-check` | 시스템 상태 확인 실패 2분 → **자동 복구(recover)** | 유지 |
| `dudoong-prod-ec2-instance-check` | 인스턴스 상태 확인 실패 3분 → **자동 재부팅** | 유지 |
| `dudoong-prod-ec2-cpu` | CPU 평균 > 60% 15분 | 유지 |
| `dudoong-prod-ec2-surplus-credits-charged` | 크레딧 초과 과금 > 0 | 정상 |
| `dudoong-prod-rds-connections` | 커넥션 > 45 (max 60) | 유지 |
| `dudoong-prod-rds-cpu` | CPU 평균 > 80% 10분 | 유지 |
| `dudoong-prod-rds-freeable-memory` | 여유 메모리 평균 < 100MB 15분 | 유지 |
| `dudoong-prod-rds-free-storage` | 남은 디스크 < 3GB | 유지 |
| `dudoong-prod-https-health` (us-east-1) | 외부 HTTPS 헬스 체크 실패 2분 | 장애 |

모든 알람은 복구될 때도 메일(OK)을 보낸다. 메트릭 네임스페이스는 `DuDoong/Prod`.

## 장애 때 보는 순서

1. 대시보드 `dudoong-prod` — 요청 수가 0 으로 떨어졌나(서버·nginx), 5xx 만 올랐나(앱), 지연만 올랐나(DB·외부 API)
2. Logs Insights → 저장된 쿼리 → `dudoong/` 폴더
   - `5xx 목록` → 문제 요청의 `trace` 복사
   - `trace 로 묶어 보기` (`TRACE_ID` 를 바꿈) → 그 요청의 nginx 줄 + 백엔드 로그. Slack 500 알림의 Trace ID 도 같은 값
   - `주문 uuid 로 trace 찾기` (`ORDER_UUID` 를 바꿈) → 문의 들어온 주문의 요청 기록
   - `오류 많은 API`, `느린 API`(경로별 p95), `느린 요청`(1초 이상 개별 요청)
3. Hikari·RDS 커넥션 알람 → 느린 쿼리·배치 동시 실행 확인. 앱 재시작은 `Deployment` 재실행 또는 SSM send-command

## 출시 당일 볼 지표

- 5xx 비율 1% 미만, 502/504 0
- API p95 1초 안팎 (알람 2초)
- EC2 CPU 기준선 20% 근처, `CPUSurplusCreditsCharged` 0 유지 (오래 넘으면 인스턴스 키우기 검토)
- RDS 커넥션 30 안팎 (45 알람, 60 한계), 여유 메모리 100MB 위
- 외부 헬스 체크 정상

## 사용자가 직접 할 일

- 스택 두 개 배포 승인·실행, SNS 구독 확인 메일 두 통 클릭, 로그 보관 90일 명령
- **Slack 연결 (선택)**: AWS Chatbot(Amazon Q Developer in chat applications) 콘솔 → Slack 워크스페이스 연결 → 채널 구성에 SNS 토픽 `dudoong-ops-alert`(서울, 필요하면 us-east-1 도) 추가. 콘솔 OAuth 가 필요해 코드로 하지 않았다
- **CloudWatch 에이전트 (출시 후 선택)**: 기본 EC2 지표에는 메모리·디스크가 없다. 필요하면 운영 서버에 에이전트를 깔아 `mem_used_percent`·`disk_used_percent` 를 보낸다 (커스텀 지표 몇 개, 월 $1 안팎)

## 비용 (월, 대략)

| 항목 | 금액 |
|---|---|
| 커스텀 지표 6개 (메트릭 필터) × $0.30 | $1.8 |
| 표준 알람 14개 × $0.10 | $1.4 |
| 대시보드 1개 (계정 무료 3개를 넘으면) | $0 ~ $3 |
| Route53 헬스 체크 (AWS 엔드포인트 + HTTPS 옵션) | 약 $1.5 |
| 로그 수집 증가 (JSON 키 추가로 nginx 줄이 조금 길어짐) + 보관 90일 | $0.5 ~ $1 |
| **합계** | **약 $5 ~ $8** |

Logs Insights 쿼리는 스캔한 양만큼($0.0076/GB) 따로 나온다 — 기간을 짧게 잡아 쓴다.

## 되돌리기

- 알람·대시보드: `aws cloudformation delete-stack --stack-name dudoong-monitoring` (us-east-1 은 `dudoong-monitoring-healthcheck`). 로그 그룹은 스택 밖이라 지워지지 않는다
- nginx 로그 형식: compose 의 nginx 를 이전 버전으로 되돌려 배포 (그 사이 nginx JSON 필터는 0)
