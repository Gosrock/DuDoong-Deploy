# 보안 설정 배포 절차 (Deploy #30)

> 퍼블릭 리포라 실제 IP·비밀번호·키는 여기 적지 않는다

이번 변경: nginx 전달 헤더 재작성·보안 헤더·로그 쿼리스트링 제거, nginx 1.30 업그레이드.

---

## 1. 배포 전에 할 일 (순서대로)

### ① nginx 이미지 빌드

compose 가 `water0641/dudoong-nginx:1.8.0` 을 쓴다. 머지하기 전에 PR 마지막 커밋에 `Nginx-v1.8.0` 태그를 push 해서 이미지를 먼저 만든다 (Actions "Build & Docker Push - Nginx").
이미지가 없을 때 머지되면 `pull` 에서 스테이징 배포가 실패하고 운영은 그대로다 → 태그 빌드 후 Deployment 를 수동 실행하면 된다.

## 2. 배포할 때 생기는 일

- 응답에 HSTS(1년, 하위 도메인 포함)·`X-Frame-Options: DENY`·`nosniff`·`Referrer-Policy` 가 붙는다. 다른 사이트가 두둥 페이지를 iframe 으로 넣으면 막힌다. 스테이징에서 결제(토스 → `/pay/confirm`) 1회 확인

## 3. 되돌리기

- nginx: compose 의 이미지를 `1.7.0` 으로 되돌려 배포

---

## 스테이징 분리 (사용자 작업)

스테이징이 운영과 같은 DB 계정·JWT 키를 쓰면 스테이징 서버 하나가 털려도 운영 데이터·토큰 위조로 이어진다. 아래는 secrets·DB 작업이라 사람이 한다.

### DB 계정

1. RDS 에 스테이징 전용 스키마와 계정을 만든다. 스테이징 앱은 `ddl-auto: update` 라 자기 스키마에는 DDL 권한이 필요하다
   ```sql
   CREATE DATABASE <스테이징 DB>;
   CREATE USER '<스테이징 계정>'@'%' IDENTIFIED BY '<새 비밀번호>';
   GRANT ALL PRIVILEGES ON <스테이징 DB>.* TO '<스테이징 계정>'@'%';
   ```
   운영 스키마에는 아무 권한도 주지 않는다
2. 스테이징에 필요한 데이터가 있으면 운영 덤프가 아니라 개인정보를 뺀 데이터로 채운다
3. SSM `/dudoong/env/staging` 의 `DB_NAME`·`MYSQL_USERNAME`·`MYSQL_PASSWORD` 를 바꾸고 스테이징 배포
4. 운영 계정 비밀번호를 스테이징이 알고 있었으므로 운영 `MYSQL_PASSWORD` 도 교체한다 (SSM `/dudoong/env/prod`·배치 `/dudoong/env/batch` 같이)

### JWT 키

1. 새 키 생성: `openssl rand -base64 64 | tr -d '\n'`
2. SSM `/dudoong/env/staging` 의 `JWT_SECRET_KEY` 만 새 값으로 바꾸고 스테이징 배포 (스테이징 사용자만 다시 로그인)
3. 운영 키는 그대로 두되, 스테이징과 같은 값이었다면 운영도 교체를 검토한다 (교체하면 운영 전체 재로그인)

### 확인

- SSM 에서 prod·staging 값이 서로 다른지 확인: `MYSQL_USERNAME`·`MYSQL_PASSWORD`·`JWT_SECRET_KEY`
- 스테이징에서 받은 토큰으로 운영 API 를 부르면 401 이어야 한다


## 하지 않기로 한 것
- Redis 비밀번호: 환경변수 추가 부담 대비 효과가 작아 적용하지 않는다(2026-10-10 결정). Redis 는 host 네트워크지만 보안 그룹이 6379 를 외부에 열지 않는다.
- ~~`/internal-api` 접근 IP 제한: 운영자 접속 환경이 고정되어 있지 않아 적용하지 않는다(2026-10-10 결정).~~ → 2026-12-12 결정을 바꿔 적용한다. 허용 목록을 DB 로 관리해 재배포 없이 바꾸고, 비상 IP 로 잠김을 막는다 (아래 "내부 어드민 등록 IP 제한", DEC-043)

---

## 해외 IP 차단 (Deploy #58)

**어드민만** 국내 IP 로 제한한다: 호스트 관리자(`/admin/`), 내부 어드민(`/internal-admin/`, `/internal-api`, `internal-admin.dudoong.com`·`staging-internal-admin.dudoong.com` 도메인 전체). 해외 IP 는 이 경로에서 403 안내 페이지를 받고, 접근 로그에 `geo_block=1` 로 남는다 (CloudWatch `dudoong-prod` / `nginx` 스트림). 모든 요청에 `geo=0/1`(국내 여부)도 남는다.

- 티켓 사이트(`/`)와 `/api` 는 막지 않는다 — 해외 관객, 검색엔진·SNS 미리보기, 카카오 챗봇 스킬. 호스트 관리자 화면이 쓰는 호스트 API 도 `/api` 아래라 열려 있다(로그인·호스트 권한 검증으로 보호)
- 처음 설계(1.9.3)는 모든 경로 차단이었다. 2026-10-25 사용자 결정으로 어드민만으로 줄였다(1.9.4)

- 허용 목록: `nginx/geo/allow-kr.conf` — APNIC KR 할당분 + AWS 서울(ap-northeast-2) EC2 대역. AWS 서울은 미국(ARIN) 등록이라 따로 넣는다(운영·스테이징 EIP, Fargate 배치)
- 서버 안·사설 대역(localhost, VPC)은 `nginx.conf` 에서 항상 허용 — 배포 헬스체크, 운영 → 스테이징 헬스체크
- TLS 점검 워크플로(GitHub 러너, 해외)는 핸드셰이크만 하므로 영향 없음

### 목록 갱신 (분기 1회 권장)

```sh
python3 scripts/gen-geo-kr.py   # 목록이 비정상적으로 작으면 파일을 쓰지 않고 실패한다
git diff --stat nginx/geo/      # 변화량 확인 후 커밋, nginx 이미지 새 태그로 빌드·배포
```

### 예외 추가 (해외 출장 등)

`nginx/geo/allow-extra.conf` 에 `<IP>/32 1;  # 사유·기한` 한 줄 추가 → nginx 이미지 새 태그 → 배포. 기한이 지나면 지운다.
퍼블릭 리포라 커밋한 IP 는 공개된다 — 사유에는 이름 대신 역할만 적는다.

### 차단 건수 보기 (CloudWatch Logs Insights, 그룹 `dudoong-prod`)

```
filter @logStream = "nginx" and @message like /geo_block=1/
| parse @message /^(?<ip>\S+) .*"(?<method>\S+) (?<path>\S+) /
| stats count() by ip | sort count() desc | limit 20
```

### 되돌리기

compose 의 nginx 이미지를 `1.9.2` 로 되돌려 배포한다.

---

## 내부 어드민 등록 IP 제한 (Deploy #131, Backend #979, DEC-043)

**내부 어드민만** 등록한 IP 로 제한한다: `internal-admin.dudoong.com`·`staging-internal-admin.dudoong.com` 도메인 전체, `dudoong.com` 의 `/internal-admin/`·`/internal-api`. 호스트 관리자(`/admin/`)·`/api`·티켓 사이트는 대상이 아니다(해외 차단만).

- 허용 목록은 **백엔드 DB `admin_ip_allowlist`** 에 있다. 내부 어드민 화면(Admin-Front #61)에서 SUPER_ADMIN 이 등록·삭제한다. 재배포 없이 바로 반영된다
- nginx 는 `auth_request` 로 요청마다 백엔드 `GET /internal-api/v1/admin-ip-allowlist/check` 에 물어본다(`nginx/admin_ip_acl.conf`, `site.conf` 의 `/__admin_ip_check`). 허용 204 → 통과, 거부 403 → 안내 화면(현재 IP 표시), 백엔드 장애 → 500(닫힘)
- 백엔드도 `/internal-api/**` 를 같은 목록으로 한 번 더 막는다 (nginx 를 거치지 않는 경우 대비)
- 해외 차단(#58)이 먼저 걸린다 — 해외 IP 는 등록돼 있어도 `allow-extra.conf` 예외가 없으면 막힌다
- 서버 안·사설 대역(localhost, VPC)은 항상 허용 — 헬스체크
- 접근 로그에 `ip_acl=204/403/500` 으로 남는다 (대상이 아닌 요청은 `-`)

### 설정값 (SSM `/dudoong/env/prod`·`/dudoong/env/staging`)

| 이름 | 뜻 |
|---|---|
| `ADMIN_IP_ACL_ENABLED` | `true` 면 차단, `false` 면 판정만 로그에 남기고 통과(확인 엔드포인트도 항상 204) |
| `ADMIN_IP_ACL_EMERGENCY_IPS` | 비상 IP (쉼표 구분, CIDR 가능). DB 와 상관없이 항상 허용. **실제 값은 SSM 에만 둔다(퍼블릭 리포)** |

### 켜는 순서

1. 백엔드 배포 (`ADMIN_IP_ACL_ENABLED=false`, 비상 IP 넣은 상태)
2. 내부 어드민 화면에서 운영진 IP 등록 ("지금 내 IP 추가")
3. nginx 이미지 배포 — 꺼진 상태라 확인 엔드포인트가 204 를 주므로 아무것도 막히지 않는다
4. 로그에서 판정 확인 후 `ADMIN_IP_ACL_ENABLED=true` 로 바꿔 백엔드 재배포. 스테이징 먼저

### 잠겼을 때 (IP 가 바뀌었거나 목록에서 빠짐)

AWS 콘솔·CLI 는 이 제한과 무관하다.

1. 지금 IP 확인: `curl -4 https://checkip.amazonaws.com`
2. SSM 파라미터의 `ADMIN_IP_ACL_EMERGENCY_IPS` 를 새 IP 로 고친다 (값 전체가 `.env` 하나라 다른 줄은 건드리지 않는다)
3. 백엔드를 재배포(같은 태그)해 `.env` 를 다시 받게 한다 → 접속해서 DB 목록을 고친다
4. 급하면 `ADMIN_IP_ACL_ENABLED=false` 로 바꿔 재배포하면 전부 통과된다

### 거부 건수 보기 (CloudWatch Logs Insights, 그룹 `dudoong-prod`)

```
filter @logStream = "nginx" and @message like /ip_acl=403/
| parse @message /^(?<ip>\S+) .*"(?<method>\S+) (?<path>\S+) /
| stats count() by ip | sort count() desc | limit 20
```

### 되돌리기

compose 의 nginx 이미지를 이 변경 전 태그로 되돌려 배포한다 (백엔드 필터는 `ADMIN_IP_ACL_ENABLED=false` 로 끈다).

---

## 보안 탐지 (EP15, Deploy #136)

기록만 있고 알림이 없던 곳, 앱 밖 경로(AWS 계정·DB 직접 접속·S3 파일)를 메일 알림으로 잇는다. 알림은 모두 SNS `dudoong-security-alert`(서울) → `/dudoong/infra/alert-email`.
운영 알림(#128 `dudoong-ops-alert`)과 토픽·스택을 나눴다 — 보안 메일은 따로 걸러 볼 수 있게.

| 무엇 | 어디 |
|---|---|
| SNS·GuardDuty·CloudTrail 이벤트 규칙 9개·개인정보 접근 지표 필터 2개·알람 3개 | `infra/security-detection.yml` → 스택 `dudoong-security-detection` (서울) |
| IAM 변경·전역 콘솔 로그인 이벤트를 서울로 전달 | `infra/security-detection-us-east-1.yml` → 스택 `dudoong-security-detection-us-east-1` (us-east-1) |
| CloudTrail S3 데이터 이벤트 (`dudoong-private` GetObject) | 트레일 `dudoong-trail` — 2026-10-10 CLI 로 만든 스택 밖 리소스라 아래 CLI 명령 |
| RDS 감사 로그 (MariaDB Audit Plugin) | 옵션 그룹 + 인스턴스 설정 — 스택 밖, 아래 CLI 명령 (**적용 전에 다시 확인받기**) |
| 로그 보관 400일 | 로그 그룹이 스택 밖 — 아래 CLI 명령 |

### 배포 순서

비용·운영 영향이 있는 단계(②④⑤)는 실행 전에 다시 확인받는다 (이슈 #136 합의).

```bash
P="--profile dudoong-infra-admin"

# ① 서울 스택 (IAM 리소스 없음). 변경 세트를 보고 실행
aws cloudformation deploy --stack-name dudoong-security-detection --template-file infra/security-detection.yml \
  --region ap-northeast-2 $P --no-execute-changeset
#   → 출력된 describe-change-set 으로 확인 후
aws cloudformation execute-change-set --change-set-name <위 출력의 ARN> --region ap-northeast-2 $P
#   메일로 온 SNS 구독 확인 링크를 누른다 (토픽 dudoong-security-alert)

# ② us-east-1 전달 스택 (서울 스택 뒤에. 역할 1개를 만들어 CAPABILITY_NAMED_IAM)
aws cloudformation deploy --stack-name dudoong-security-detection-us-east-1 \
  --template-file infra/security-detection-us-east-1.yml --region us-east-1 $P \
  --capabilities CAPABILITY_NAMED_IAM --no-execute-changeset
#   → 확인 후 execute-change-set (--region us-east-1)
#   이 배포 자체가 IAM 역할·정책 생성이라 ② 가 끝난 직후의 IAM 변경부터 메일이 온다

# ③ CloudTrail S3 데이터 이벤트 — dudoong-private 의 GetObject 만 (고급 이벤트 선택기).
#    고급 선택기를 넣으면 기존 기본 선택기를 통째로 대체하므로 관리 이벤트(읽기·쓰기 모두) 선택기를 같이 넣는다.
#    ① 뒤에 하면 dudoong-sec-cloudtrail-tamper 메일(PutEventSelectors)이 한 통 온다 — 정상
aws cloudtrail put-event-selectors --trail-name dudoong-trail --region ap-northeast-2 $P \
  --advanced-event-selectors '[
    {"Name":"management-all","FieldSelectors":[{"Field":"eventCategory","Equals":["Management"]}]},
    {"Name":"dudoong-private-getobject","FieldSelectors":[
      {"Field":"eventCategory","Equals":["Data"]},
      {"Field":"resources.type","Equals":["AWS::S3::Object"]},
      {"Field":"eventName","Equals":["GetObject"]},
      {"Field":"resources.ARN","StartsWith":["arn:aws:s3:::dudoong-private/"]}]}]'
aws cloudtrail get-event-selectors --trail-name dudoong-trail --region ap-northeast-2 $P   # AdvancedEventSelectors 2개 확인

# ④ 로그 보관 30일 → 400일 (#128 의 90일 계획을 덮는다. 감사 로그 확인 기간을 1년 넘게)
for G in dudoong-prod /dudoong/batch; do
  aws logs put-retention-policy --log-group-name "$G" --retention-in-days 400 --region ap-northeast-2 $P
done
#   dudoong-staging 은 7일 그대로 (스테이징은 감사 대상 아님)
```

**⑤ RDS 감사 로그 (적용 전에 다시 확인)** — 인스턴스 `dudoong`(MySQL 8.4.11, 지금 옵션 그룹 `default:mysql-8-4`):

- AWS 문서(RDS 사용자 안내서 "MariaDB Audit Plugin support for MySQL"): MySQL 5.7·8.0·**8.4** 지원. `describe-option-group-options` 로도 8.4 에 `MARIADB_AUDIT_PLUGIN`(마이너 3 이상, Persistent·Permanent 아님) 확인
- **추가할 때는 재시작이 필요 없다** — 옵션 그룹이 적용되는 즉시 감사가 시작된다. 단 문서에 "추가하면 중단(outage)이 생길 수 있다, 유지 관리 시간이나 한산할 때 하라"고 적혀 있다 → 새벽에
- **제거할 때는 인스턴스가 자동으로 재시작된다** (플러그인 빼기·옵션 그룹 되돌리기 모두). 끄고 싶으면 먼저 CloudWatch 내보내기만 끈다(재시작 없음)
- 감사 대상: `CONNECT`(접속·실패·종료) + `QUERY_DDL` + `QUERY_DCL`. DML·SELECT 는 넣지 않는다(앱 쿼리 전부가 남아 양·비용이 크다). 사람이 접속해서 데이터를 본 것은 CONNECT 로 "누가 어디서 언제 접속했는지"까지 남는다
- 제외 사용자: `rdsadmin`(RDS 가 매초 상태 확인). 앱 계정은 빼지 않는다 — 앱 계정 비밀번호가 새서 누가 DDL(DROP 등)을 하면 잡아야 하고, 앱은 DDL·DCL 을 하지 않으므로 앱 계정 줄은 커넥션 풀의 CONNECT 정도다. 참고: CONNECT 는 제외 목록과 상관없이 모든 사용자를 기록한다(문서)

```bash
aws rds create-option-group --option-group-name dudoong-mysql84-audit --engine-name mysql --major-engine-version 8.4 \
  --option-group-description "dudoong MySQL 8.4 + MariaDB audit plugin (Deploy #136)" --region ap-northeast-2 $P
aws rds add-option-to-option-group --option-group-name dudoong-mysql84-audit --region ap-northeast-2 $P \
  --options '[{"OptionName":"MARIADB_AUDIT_PLUGIN","OptionSettings":[
    {"Name":"SERVER_AUDIT_EVENTS","Value":"CONNECT,QUERY_DDL,QUERY_DCL"},
    {"Name":"SERVER_AUDIT_EXCL_USERS","Value":"rdsadmin"}]}]'
# 한산한 시간에: 옵션 그룹 교체 + 감사 로그 CloudWatch 내보내기 (내보내기 설정 변경은 재시작 없음)
aws rds modify-db-instance --db-instance-identifier dudoong --option-group-name dudoong-mysql84-audit \
  --cloudwatch-logs-export-configuration '{"EnableLogTypes":["audit"]}' --apply-immediately --region ap-northeast-2 $P
aws rds describe-db-instances --db-instance-identifier dudoong --region ap-northeast-2 $P \
  --query 'DBInstances[0].{status:DBInstanceStatus,og:OptionGroupMemberships,exports:EnabledCloudwatchLogsExports}'
# 로그 그룹 /aws/rds/instance/dudoong/audit 가 생기면 보관 400일
aws logs put-retention-policy --log-group-name /aws/rds/instance/dudoong/audit --retention-in-days 400 --region ap-northeast-2 $P
```

### 무엇을 알리나

| 규칙·알람 | 조건 | 비고 |
|---|---|---|
| `dudoong-sec-guardduty-finding` | GuardDuty 결과 심각도 4 이상 | 15분마다 갱신. RDS 로그인 이상은 학습 기간(최대 2주) 뒤부터 |
| `dudoong-sec-console-login` | 루트 콘솔 로그인(성공·실패), 모든 콘솔 로그인 실패 | 전역 로그인은 us-east-1 → 전달 |
| `dudoong-sec-iam-change` | IAM 사용자·로그인 프로필·액세스 키·정책 연결·인라인 정책·신뢰 정책·정책 버전·MFA 해제·OIDC 공급자 변경 | us-east-1 → 전달. **스택 배포(역할·정책 변경)에도 울린다** |
| `dudoong-sec-sg-ingress` | 보안 그룹 인바운드 추가·삭제·수정 | |
| `dudoong-sec-ssm-env-read` | `/dudoong/env/*` 를 서버 역할(`ec2-docker-log-write-iam`)·배치 실행 역할(`dudoong-batch-execution`)·배치 배포 역할(`dudoong-github-batch`) 아닌 주체가 읽음 | 읽기 이벤트라 규칙 상태가 `ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS`. 사람이 콘솔·CLI 로 .env 를 열어도 울린다(의도) |
| `dudoong-sec-rds-snapshot` | 스냅샷 공유(속성 변경)·S3 내보내기·복사 | |
| `dudoong-sec-s3-policy` | 버킷 정책·ACL·퍼블릭 액세스 차단(버킷·계정) 변경 | |
| `dudoong-sec-cloudtrail-tamper` | 트레일 기록 중지·삭제·설정·이벤트 선택기 변경 | |
| `dudoong-sec-guardduty-tamper` | 탐지기 삭제·끄기·억제(자동 보관) 필터 생성·수정 | |
| `dudoong-sec-privacy-export` | 개인정보 엑셀 반출 5분 1건 이상 | ALARM 으로 바뀔 때 1통 |
| `dudoong-sec-privacy-surge` | 개인정보 접근(모든 유형) 1시간 600건 이상 | 2026-12 첫 주 시간당 최대 269건 |
| `dudoong-sec-privacy-night` | KST 00~06시 1시간 150건 이상 | 같은 주 심야 하루 약 110건. 지표 수학 `HOUR()`(UTC 15~21시) |

알람 기준은 스택 파라미터(`PrivacyHourlyThreshold`·`PrivacyNightHourlyThreshold`·`PrivacyExportThreshold`)로 바꾼다. 출시 뒤 2~4주 실제 양을 보고 조정한다.

**한계 (사람별 대량 조회)**: 지표 필터는 "아무 사람이나 1시간 N건"을 표현하지 못한다(사람별 차원을 두면 사람 수만큼 지표 요금, 알람은 사람마다 따로 필요). 그래서 전체 건수 급증·심야·반출 알람으로 잡고, 울리면 아래 사람별 쿼리로 누가 했는지 본다. 한 사람이 평소 수준(시간당 100~200건) 안에서 천천히 긁어 가면 알람이 울리지 않는다 — 주 1회 사람별 쿼리로 확인하거나, 필요해지면 Contributor Insights 규칙(사람별 상위 기여자 알람, 월 약 $0.5)을 검토한다.

**자리만 잡은 것**: 백엔드 #993 이 로거 `AUDIT.Security` 로 로그인·401(위조 토큰)·403 을 남기면, 실제 줄을 `aws logs test-metric-filter` 로 대조해 `security-detection.yml` 의 주석 처리된 `SecurityEventFilter` 를 채운다.

### 알림을 받았을 때 1차 확인

공통: 메일의 **이벤트 ID** 로 콘솔 → CloudTrail → 이벤트 기록(메일에 적힌 리전) → 이벤트 ID 로 찾아 원문(`requestParameters`)을 본다. **본인·동료가 한 작업이면 끝.** 아니면 아래.

- **콘솔 로그인 (루트·실패)**: 루트 로그인은 평소 없어야 한다. 본인이 아니면 루트 비밀번호 변경, MFA 확인, IAM → 자격 증명 보고서 확인. 실패가 반복되면 IP 확인 후 해당 사용자 비밀번호 교체
- **IAM 변경**: 스택 배포·Actions(배치 배포) 시각과 겹치면 정상(주체가 `dudoong-cfn-exec-batch`·`dudoong-infla-admin` 등). 모르는 액세스 키 생성이면 즉시 `aws iam update-access-key --status Inactive --user-name <사용자> --access-key-id <키>` 후 조사
- **보안 그룹 인바운드**: `aws ec2 describe-security-group-rules --filters Name=group-id,Values=<sg>` 로 열린 규칙 확인. 모르는 `0.0.0.0/0`(특히 22·3306·6379)이면 바로 `revoke-security-group-ingress`. RDS 보안 그룹 ID 는 SSM `/dudoong/infra/rds-sg-id`
- **SSM 앱 설정 읽기**: 사람이 일부러 연 게 아니면 `.env` 가 샌 것으로 본다 → 위 "스테이징 분리"의 DB 비밀번호·JWT 키 교체 절차를 운영에 적용, 해당 주체의 키·세션 차단
- **RDS 스냅샷**: `aws rds describe-db-snapshot-attributes --db-snapshot-identifier <스냅샷>` — `restore` 속성에 모르는 계정·`all` 이 있으면 바로 제거, 내보내기는 `aws rds describe-export-tasks` 후 `cancel-export-task`
- **S3 정책·퍼블릭 차단**: `aws s3api get-bucket-policy --bucket <버킷>`, `get-public-access-block` 으로 확인 후 되돌린다. `dudoong-private` 이 공개되면 안 된다
- **CloudTrail 변경**: `aws cloudtrail get-trail-status --name dudoong-trail` 가 `IsLogging: true` 인지, `get-event-selectors` 가 위 ③ 과 같은지. 꺼져 있으면 `aws cloudtrail start-logging --name dudoong-trail`
- **GuardDuty 결과**: 메일의 콘솔 링크 → 결과 상세(리소스·IP·행위). 자주 나오는 것:
  - `UnauthorizedAccess:IAMUser/*`·`*/InstanceCredentialExfiltration*`: 자격 증명 유출 의심 → 해당 키 비활성·역할 세션 무효화(IAM → 역할 → "활성 세션 취소")
  - `Recon:EC2/PortProbeUnprotectedPort`·`UnauthorizedAccess:EC2/SSHBruteForce`: 보안 그룹에 열린 포트 확인
  - `CredentialAccess:RDS/*`·`*:RDS/AnomalousBehavior*`: RDS 로그인 이상 → 아래 RDS 감사 로그 쿼리로 접속 주체·IP 확인, 비밀번호 교체
  - `Policy:S3/*`·`Exfiltration:S3/*`: S3 접근 이상 → 아래 S3 데이터 이벤트 확인
  - 오탐이면 콘솔에서 "보관(Archive)". **억제 규칙(필터)을 만들면 `dudoong-sec-guardduty-tamper` 가 울린다** — 만들 때 이슈에 사유를 남긴다
- **개인정보 반출·급증·심야**: CloudWatch Logs Insights, 그룹 `dudoong-prod`, 기간은 알람 시각 앞뒤 1~2시간

```
# 사람별 1시간 건수 (급증·심야 알람)
filter @logStream = "backend" and @message like /\[AUDIT\] PRIVACY type=/
| parse @message /type=(?<type>\S+) action=(?<action>\S+) actor=(?<actor>\d+) actorType=(?<actorType>\S+) path=(?<path>\S+)/
| stats count() as n, count_distinct(path) as paths by actor, actorType, bin(1h) as hour
| sort n desc | limit 20

# 반출 목록 (반출 알람)
filter @logStream = "backend" and @message like /\[AUDIT\] PRIVACY type=EXPORT/
| parse @message /action=(?<action>\S+) actor=(?<actor>\d+) actorType=(?<actorType>\S+) path=(?<path>\S+) target=(?<target>\S+) count=(?<rows>\S+) ip=(?<ip>\S+) result=(?<result>\S+)/
| fields @timestamp, actor, actorType, path, rows, ip, result
| sort @timestamp desc
```

  `actor` 는 사용자 id, `actorType` 은 `HOST`(호스트 운영 `/api`)·`ADMIN`(운영 어드민 `/internal-api`). 같은 내용이 DB `tbl_privacy_access_log` 에도 있다(요청 조건·정보주체 id 포함). 평소와 다른 사람·공연·시간이면 그 호스트에 확인하고, 계정 탈취가 의심되면 해당 사용자를 정지한다

- **S3 파일 다운로드 기록** (`dudoong-private`): 데이터 이벤트는 CloudTrail 이벤트 기록(콘솔)에 나오지 않는다. S3 `dudoong-cloudtrail-*` 버킷의 로그 파일을 Athena 로 보거나, 짧은 기간이면 내려받아 `eventName == "GetObject"` 를 거른다 (버킷 이름은 SSM `/dudoong/infra/cloudtrail-bucket`)
- **RDS 감사 로그** (⑤ 적용 뒤, 그룹 `/aws/rds/instance/dudoong/audit`). 줄 형식: `시각,서버,사용자,접속지,연결ID,쿼리ID,동작,DB,쿼리,반환코드`

```
# 실패한 접속·DDL·DCL
filter @message like /FAILED_CONNECT|,QUERY,/
| sort @timestamp desc | limit 100

# 사용자·접속지별 접속 수 (앱 계정이 아닌 사람 접속 찾기)
filter @message like /,CONNECT,/
| parse @message /^[^,]*,[^,]*,(?<user>[^,]*),(?<host>[^,]*),/
| stats count() by user, host | sort count() desc
```

### 끄는 법 / 되돌리기

- 알림 하나만 잠시 끄기: 이벤트 규칙 `aws events disable-rule --name <규칙> --region ap-northeast-2`, 알람 `aws cloudwatch disable-alarm-actions --alarm-names <알람>`. 다시 켤 때 SSM 규칙은 `enable-rule` 이 아니라 스택 재배포(상태가 `ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS` 라서)
- 전부: `aws cloudformation delete-stack --stack-name dudoong-security-detection-us-east-1 --region us-east-1` 후 `--stack-name dudoong-security-detection --region ap-northeast-2`. **GuardDuty 탐지기도 같이 지워져 지난 결과가 사라진다** — 잠시 멈추려면 `aws guardduty update-detector --detector-id <ID> --no-enable`(이때 tamper 메일이 온다)
- S3 데이터 이벤트: 관리 이벤트만 남기기 `aws cloudtrail put-event-selectors --trail-name dudoong-trail --advanced-event-selectors '[{"Name":"management-all","FieldSelectors":[{"Field":"eventCategory","Equals":["Management"]}]}]'`
- RDS 감사 로그: 내보내기만 끄기(재시작 없음) `aws rds modify-db-instance --db-instance-identifier dudoong --cloudwatch-logs-export-configuration '{"DisableLogTypes":["audit"]}' --apply-immediately`. 플러그인까지 빼려면 `--option-group-name default:mysql-8-4` — **자동 재시작**되므로 한산한 시간에
- 로그 보관: `put-retention-policy` 를 원래 값(30)으로

### 비용 (월, 대략 — 서울)

| 항목 | 금액 |
|---|---|
| GuardDuty 기본 탐지 (CloudTrail 관리 이벤트·VPC 흐름·DNS 로그 분석, 서버 2대 규모) | $1 ~ $4 |
| GuardDuty S3 보호 (S3 데이터 이벤트 분석) | $0.5 미만 |
| GuardDuty RDS 로그인 보호 (인스턴스 vCPU 기준, db.t4g.micro 2 vCPU) | $1 ~ $3 |
| CloudTrail S3 데이터 이벤트 (`dudoong-private` GetObject, 10만 건당 $0.10) + S3 저장 | $0.1 미만 (다운로드 양에 비례) |
| 커스텀 지표 2개 × $0.30 + 알람 3개 × $0.10 | $0.9 |
| EventBridge (AWS 서비스 이벤트 무료, us-east-1 → 서울 전달은 100만 건당 $1) · SNS 메일(월 1,000건 무료) | $0 |
| 로그 보관 400일 — `dudoong-prod` 지금 저장량 약 255MB(30일분, 압축 기준) → 400일분 약 3.4GB × $0.03 | 다 차면 약 $0.1 (#128 JSON 로그로 조금 늘 수 있음). `/dudoong/batch` 는 0.7MB 라 무시 |
| RDS 감사 로그 CloudWatch 수집 (CONNECT·DDL·DCL 만, 월 수십 MB 예상 × 수집 $0.76/GB) | $0.1 미만 |
| **합계** | **약 $3 ~ $8** (GuardDuty 처음 30일 무료) |

GuardDuty 실제 금액은 30일 무료 기간 중 콘솔 → GuardDuty → 사용량(Usage)에서 예상액을 본다. 예상보다 크면 S3·RDS 보호부터 끈다(스택의 `Features` 를 `DISABLED` 로).
