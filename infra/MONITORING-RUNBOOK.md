# 운영 관측성 런북 (Deploy #127)

> 퍼블릭 리포라 실제 ID·메일은 여기 적지 않는다. 값은 SSM `/dudoong/infra/*` 에서 읽는다.

출시 전 "로그는 모이지만 숫자와 알림이 없는" 상태를 메운다.

| 무엇 | 어디 |
|---|---|
| nginx 접근 로그 한 줄 JSON (응답 시간 `rt`·업스트림 `urt`/`ust`·`trace`) | `nginx/nginx.conf` `log_format trace` (nginx 1.9.9+) |
| 모든 컨테이너 awslogs `non-blocking` + 호스트 어드민(`admin`) 로그 + nginx 1.9.9 | 다음 PR(브랜치 `feature/127-observability-compose`)의 `docker-compose.prod.yml`·`docker-compose.staging.yml` |
| 운영 알림 SNS `dudoong-ops-alert`, 메트릭 필터·알람, 대시보드 `dudoong-prod`, 저장 쿼리 | `infra/monitoring.yml` → 스택 `dudoong-monitoring` (서울) |
| 외부 헬스 체크 `https://dudoong.com/api/v1/examples/health` 30초 | `infra/monitoring-healthcheck.yml` → 스택 `dudoong-monitoring-healthcheck` (us-east-1) |

## 배포 순서

PR 이 두 개다. compose 를 바꾸는 머지는 Deployment 의 `docker-compose up -d` 가 바뀐 서비스를 **다시 만든다**
(backend 가 뜨는 동안 502). 그래서 compose 변경은 한 PR 에 모아 운영 재시작을 한 번으로 줄인다.

1. **PR ① (#127 본체: nginx.conf + 스택 + 런북) 머지**
   - `infra/**` 는 Deployment 의 `paths-ignore` 라 배포를 돌리지 않지만, **`nginx/**` 는 제외 목록에 없어 Deployment 가 돈다**
     (스테이징 job → 운영 job 승인 대기). compose 가 그대로라 `up -d` 는 운영 컨테이너를 다시 만들지 않는다
     (이미지 태그 고정, 설정 같음 — 소스 rsync·.env·인증서 확인만 한다). nginx.conf 는 이미지에 구워져 있어 이 머지만으로는 바뀌지 않는다.
     스테이징은 `:dev` 태그(front·admin)에 새 이미지가 있으면 그 컨테이너만 다시 만들어진다
   - 운영 job 은 승인하지 않고 거절·방치해도 된다 (바뀌는 것이 없다)
2. **nginx 이미지**: main 의 머지 커밋에 `Nginx-v1.9.9` 태그 push → Actions "Build & Push (ECR) - Nginx" → ECR `dudoong-nginx:1.9.9`.
   이미지 빌드는 태그 push 때만 돈다. **이미지가 ECR 에 생긴 것을 확인한 뒤** 다음 단계로
   (`aws ecr describe-images --repository-name dudoong-nginx --image-ids imageTag=1.9.9 --profile claude-ro`). 이미지가 없을 때 PR ② 를 머지하면 compose pull 이 실패한다
3. **PR ② (`feature/127-observability-compose`) 머지** — compose 의 nginx `1.9.9`(운영·스테이징) + `admin` awslogs + 모든 awslogs `non-blocking`.
   Deployment 가 돌며 logging 설정이 바뀐 backend·front·admin·internal-admin·nginx 를 **한 번에** 다시 만든다 → 새벽 등 한산한 때, 스테이징 확인 후 운영 승인
4. 스테이징·운영에서 JSON 로그 확인 — Logs Insights, 그룹 `dudoong-staging` / `dudoong-prod`:
   `filter @logStream = "nginx" | fields @timestamp, status, uri, rt, urt, trace | sort @timestamp desc | limit 20`
   (`status`·`rt` 열이 채워지면 정상). `admin` 스트림이 생겼는지도 본다. 아래 "운영 nginx 1.9.5 → 1.9.9" 확인 항목도 이때
5. **스택** (관리자 프로필). 변경 세트를 만들어 보고 실행한다:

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

6. **메일 구독 확인**: SNS 구독 확인 메일이 두 통 온다(서울·us-east-1, 둘 다 토픽 이름 `dudoong-ops-alert`). 각각 링크를 눌러야 알림이 간다
7. 알람 상태 확인: 콘솔 → CloudWatch → 경보. 처음 몇 분은 `데이터 부족`이 정상

스택(5)은 1~4 보다 먼저 배포해도 된다 — 그동안 nginx JSON 필터만 맞는 줄이 없어 0 이고, 백엔드 ERROR·Hikari·EC2·RDS 알람은 바로 동작한다.

## 운영 nginx 1.9.5 → 1.9.9 (4단계 건너뜀)

운영 compose 는 1.9.5 에 머물러 있고 1.9.6~1.9.8 은 스테이징에만 나갔다. PR ② 로 운영이 1.9.9 가 되면 아래가 **운영에 처음** 들어간다.

| 버전 | 변경 (커밋) | 운영 영향 |
|---|---|---|
| 1.9.6 | #92 (bbe9498): `/_next/image` 차단을 호스트별로(`staging.dudoong.com` 만 열고 나머지는 계속 404), `location /` 프록시를 `localhost:3000` → `127.0.0.1:3000`, `/csp-report` IP 당 5r/s(burst 10, 넘으면 429), 선물 토큰(`/gifts/<token>`, `/api/v2/gifts/<token>`) 로그 가림 | 운영 v1 티켓(dudoong-ticket)이 IPv4 루프백에서도 듣는지가 관건. `/csp-report` 는 v1 에 없는 경로라 404 |
| 1.9.7 | #105 (b6b2bd3): 호스트 초대 토큰(`/host-invitations/<token>`, `/api/v2/host-invitations/<token>/…`) 로그 가림, `/host-invitations/` 문서만 `Referrer-Policy: no-referrer` | 나머지 경로 Referrer-Policy 는 그대로 |
| 1.9.8 | #122 (0d12d79): 업스트림 응답 헤더 버퍼 16k (`proxy_buffer_size 16k` 등, 모든 proxy_pass) | 큰 응답 헤더 502 방지. 연결당 메모리가 조금 늘지만 트래픽 규모에서 무시할 수준 |
| 1.9.9 | #127: 접근 로그 JSON | 로그 형식만 |

운영 반영 직후 확인:
- `https://dudoong.com/` 티켓 화면, 공연 상세, 로그인(카카오) — `location /` 가 `127.0.0.1:3000` 으로 바뀌어 front 가 IPv4 로 안 들으면 여기서 502. 그러면 바로 nginx 1.9.5 로 되돌린다
- `https://dudoong.com/_next/image?url=...` 가 여전히 404 (v1 차단 유지)
- `/admin/`(호스트 어드민), `internal-admin.dudoong.com`, `/api/v1/examples/health` 200
- 선물·초대 링크로 들어간 요청이 로그에 `***` 로 남는지 (Logs Insights `filter uri like /gifts|host-invitations/`)
- 대시보드 5xx·502/504 가 배포 뒤 0 으로 돌아오는지

## 알람 목록

| 알람 | 조건 | 데이터 없음 |
|---|---|---|
| `dudoong-prod-nginx-5xx` | 5xx 5분 합 ≥ 10 (헬스 체크 제외) | 정상 |
| `dudoong-prod-nginx-502-504` | 502/504 1분 ≥ 5 (헬스 체크 포함) | 정상 |
| `dudoong-prod-api-latency-p95` | `/api/*` p95 > 2초, 1분 단위 5분 연속 | 정상 |
| `dudoong-prod-backend-error` | 백엔드 `[ERROR]` 5분 ≥ 5 | 정상 |
| `dudoong-prod-hikari-timeout` | `Connection is not available` ≥ 1 (복구 메일 없음) | 정상 |
| `dudoong-prod-ec2-system-check` | 시스템 상태 확인 실패 2분 → **자동 복구(recover)** | 유지 |
| `dudoong-prod-ec2-instance-check` | 인스턴스 상태 확인 실패 3분 → **자동 재부팅** | 유지 |
| `dudoong-prod-ec2-cpu` | CPU 평균 > 60% 15분 | 유지 |
| `dudoong-prod-ec2-surplus-credits-charged` | 크레딧 초과 과금 > 0 | 정상 |
| `dudoong-prod-rds-connections` | 커넥션 > 45 (max 60) | 유지 |
| `dudoong-prod-rds-cpu` | CPU 평균 > 80% 10분 | 유지 |
| `dudoong-prod-rds-freeable-memory` | 여유 메모리 평균 < 64MB 15분 (평소 100~170MB) | 유지 |
| `dudoong-prod-rds-free-storage` | 남은 디스크 < 3GB | 유지 |
| `dudoong-prod-https-health` (us-east-1) | 외부 HTTPS 헬스 체크 실패 2분 | 장애 |

1건 알람(Hikari)을 뺀 모든 알람은 복구될 때도 메일(OK)을 보낸다. 메트릭 네임스페이스는 `DuDoong/Prod`.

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
- RDS 커넥션 30 안팎 (45 알람, 60 한계), 여유 메모리 100MB 안팎 (64MB 알람)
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
- nginx: compose 의 nginx 를 `1.9.5`(운영 이전 버전)로 되돌려 배포 — 1.9.6~1.9.8 변경도 같이 빠진다. 그 사이 nginx JSON 필터는 0
