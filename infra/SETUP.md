# 인프라 설정 (처음 한 번)

> WorkBook EP09 · Deploy #28 · 퍼블릭 리포라 실제 ID·시크릿은 여기 적지 않는다

설정값과 시크릿은 **AWS SSM Parameter Store** 에 두고, GitHub 에는 **AWS 계정 ID 하나**만 둔다.

```
SSM Parameter Store (서울 리전)
  /dudoong/infra/*        인프라 설정값 — bootstrap-ssm.sh 가 자동으로 찾아 등록
  /dudoong/env/prod       운영 .env      (SecureString) ← 운영 서버가 배포 때 직접 읽음
  /dudoong/env/staging    스테이징 .env  (SecureString) ← 스테이징 서버가 배포 때 직접 읽음
  /dudoong/env/batch      배치 .env      (SecureString) ← ECS 가 배치 태스크에 직접 넣음
GitHub
  리포지토리 secret AWS_ACCOUNT_ID   (그 밖의 Secrets/Variables 불필요)
  Environment DuDoong-Infra          (secret 없음, 승인 관문만: 필수 승인자 + main 브랜치만)
```

값을 바꿀 때: AWS 콘솔 → Systems Manager → Parameter Store 에서 수정 → 앱은 다음 배포, 인프라는 스택 다시 배포.

---

## 1. .env 파일 3개 받아 두기 (내 컴퓨터)

서버 키(`~/Desktop/두둥/*.pem`)로 받는다. 받은 파일은 다 쓰고 바로 지운다.

```bash
scp -i <운영 키>     ubuntu@<운영 IP>:~/srv/ubuntu/.env ./prod.env
scp -i <스테이징 키> ubuntu@<스테이징 IP>:~/srv/ubuntu/.env ./staging.env
ssh -i <센터 키> ubuntu@<센터 IP> 'sudo cat /root/dudoong/.env.prod' > ./batch.env
```

- 운영·스테이징은 **지금 서버에 실제로 쓰이는 파일**을 그대로 올린다
- 배치 파일의 Redis 줄은 그대로 둬도 된다 (태스크가 사이드카로 덮어쓴다)

## 2. AWS CloudShell (관리자 계정)

콘솔 위쪽 **CloudShell(>_)** → **Actions → Upload file** 로 위 3개 파일을 올린 뒤:

```bash
git clone https://github.com/Gosrock/DuDoong-Deploy.git && cd DuDoong-Deploy

# ① SSM 등록: 인프라 ID 자동 탐색 + .env 3개 (값은 화면에 안 나온다)
bash infra/bootstrap-ssm.sh --email <배치 실패 알림 메일> \
  --prod-env ~/prod.env --staging-env ~/staging.env --batch-env ~/batch.env

# ② 스택 (파라미터 없음 — 값은 SSM 에서 읽는다)
cf() { aws cloudformation deploy --stack-name "$1" --template-file "infra/$2" --capabilities CAPABILITY_NAMED_IAM; }
cf dudoong-github-deploy-role  github-deploy-role.yml     # 배포 파이프라인 역할 + GitHub OIDC 공급자
cf dudoong-server-env-access   server-env-access.yml      # 서버가 자기 .env 만 SSM 에서 읽는 권한
cf dudoong-staging-control     staging-control.yml        # 어드민 스테이징 켜기/끄기 + 02:00 자동 종료(처음엔 꺼짐)
aws iam create-service-linked-role --aws-service-name ecs.amazonaws.com || true   # ECS 처음 사용
cf dudoong-github-batch-role   github-batch-role.yml      # 배치 워크플로 역할 + 권한 경계
cf dudoong-tls-cert-access    tls-cert-access.yml        # 서버가 자기 도메인 _acme-challenge TXT 만 고치는 권한 (HTTPS 인증서)

# ③ 받은 파일 지우기 (CloudShell 홈은 계속 남는 저장소다)
rm -f ~/prod.env ~/staging.env ~/batch.env && ls ~/*.env 2>/dev/null || echo "지움"
```

- 서버 `.env` 읽기·스테이징 제어 권한은 **IMDSv2 로 받은 자격 증명만** 허용한다 (`ec2:RoleDelivery`). 서버의 AWS CLI v2·백엔드 AWS SDK v2 는 IMDSv2 를 쓰므로 그대로 동작하고, IMDSv1 경로(SSRF 등)로 새는 자격 증명으로는 `.env` 를 못 읽는다. 운영 서버 IMDSv2 강제는 Deploy #27

①의 마지막 줄에 나온 계정 ID 를 다음 단계에 쓴다. 내 컴퓨터의 `.env` 3개도 지운다.

## 3. GitHub (DuDoong-Deploy)

1. Settings → Secrets and variables → Actions → **Repository secrets** → `AWS_ACCOUNT_ID` = 계정 ID
2. Settings → Environments → **`DuDoong-Infra`** 만들기 (secret 은 넣지 않는다)
   - **Required reviewers** 1명 이상, Deployment branches = **`main` 만**
   - 배치 반영·수동 실행(정산은 호스트에게 메일·알림톡을 실제로 보낸다)·이미지 복사가 승인 뒤에만 돈다
3. (권장) Settings → Branches → `main` 보호: PR 리뷰 필수

## 4. 확인

- 다음 배포 로그에 `.env: SSM /dudoong/env/staging 사용`, `... /dudoong/env/prod 사용` 이 나오면 서버 이관 끝
- 스테이징 자동 종료 켜기: SSM `/dudoong/infra/staging-auto-stop-state` = `ENABLED` (대문자) → `cf dudoong-staging-control staging-control.yml` 다시 실행
- SSM 값만 바꾸면 자동 반영되지 않는다: 앱 `.env` 는 다음 배포 때, 배치 값은 Actions "Infra Deploy (batch)" 수동 실행, 그 밖의 스택은 `cf ...` 다시 실행
- 스테이징 켜기·끄기는 Actions → "Staging Power" (status / start / stop) 에서만. start 는 켠 뒤 main 최신 버전을 배포한다. Deployment(main 머지)는 스테이징이 꺼져 있으면 스테이징 배포를 건너뛴다
- 배치: `infra/BATCH-RUNBOOK.md`
- 보안 탐지(GuardDuty·AWS 이상 행위·개인정보 반출 알림, 스택 `dudoong-security-detection`): `infra/SECURITY-RUNBOOK.md` "보안 탐지 (EP15)" (Deploy #136)
- 내부 어드민 스테이징 버튼: 운영 .env(SSM `/dudoong/env/prod`)에 `STAGING_INSTANCE_ID=<스테이징 인스턴스 ID>` 줄을 추가하고 백엔드 새 버전 배포 (dev → v2 DDL 먼저)

## 5. 이미지 비공개 저장소 ECR (Deploy #59)

Docker Hub 공개 이미지 대신 ECR 비공개 저장소에서 받는다. VPC 엔드포인트 없이 IAM 으로만 막는다 (비용: 저장 용량만, 월 $1 안팎).

```bash
# CloudShell (관리자 계정)
cf dudoong-ecr ecr.yml   # 저장소 6개 + 서버 pull 정책 + 리포별 push 역할
```

1. Backend·Admin-Front·Front·dudoong-frontend-v2 리포에도 Repository secret `AWS_ACCOUNT_ID` 등록 (각 리포가 자기 push 역할을 맡는다)
2. Actions → **Image Copy (Docker Hub → ECR)** 를 입력 없이 실행 → compose 가 쓰는 태그를 전부 복사
3. 그 뒤 compose 를 ECR 주소로 바꾼 PR 을 머지

| 저장소 | 올리는 곳 | 태그 |
|---|---|---|
| dudoong-api | Backend `Api-v*` | 덮어쓰기 불가 |
| dudoong-batch (batch.yml) | Backend `Batch-v*` | 덮어쓰기 불가 |
| dudoong-nginx | Deploy `Nginx-v*` | 덮어쓰기 불가 |
| dudoong-internal-admin | Admin-Front `AdminFront-v*`·`dev` | `dev` 만 덮어쓰기 |
| dudoong-ticket, dudoong-admin | Front `Ticket-v*`·`Admin-v*`·`dev` | `dev` 만 덮어쓰기 |
| dudoong-front | v2 프론트(`dudoong-frontend-v2`) `v*`·`main`(→ `dev`) (#84) | `dev` 만 덮어쓰기 |

- 저장소마다 태그 있는 이미지 최근 10개만 남고, 태그 없는 이미지(덮어쓴 옛 `dev`)는 7일 뒤 지워진다
- 아직 Docker Hub 에만 올리는 리포가 있으면, 배포 전에 Image Copy 에 `dudoong-ticket:1.3.2` 처럼 넣어 복사한다
- 버전 태그는 덮어쓸 수 없어 **먼저 올린 이미지가 그 버전이 된다** → 각 리포 Settings → Rules 에 태그 ruleset (`Api-v*`·`Batch-v*`·`AdminFront-v*`·`Nginx-v*`·`Ticket-v*`·`Admin-v*` 생성은 관리자만)
- 서버에서 compose 를 직접 다룰 때는 레지스트리 값을 같이 넘긴다 (없으면 compose 가 바로 실패):
  `sudo env ECR_REGISTRY=$(sh ~/srv/ubuntu/scripts/ecr-login.sh) docker-compose -f ~/srv/ubuntu/docker-compose.prod.yml logs -f backend`
- 배치는 Backend 가 ECR `dudoong-batch` 에 바로 올린다 (Backend #825)

## 6. 스테이징 고정 IP 반납 · 루트 디스크 20GB → 10GB (Deploy #146)

스테이징 EIP 는 꺼져 있는 시간에도 요금이 나온다(11월 568시간 $2.84). 루트 디스크 gp3 20GB 는 월 $1.82. 예상 절감 월 약 $3.7.
EIP 를 반납하면 켤 때마다 퍼블릭 IP 가 바뀐다. `staging.dudoong.com`·`staging-internal-admin.dudoong.com` A 레코드(TTL 60)를 두 곳에서 새 IP 로 UPSERT 한다:
- **서버 부팅 시 자가 갱신**: systemd `dudoong-staging-dns.service`(network-online 뒤 oneshot) → `scripts/staging-dns.sh` 가 IMDSv2 로 자기 퍼블릭 IP 를 읽고, 호스티드 존 ID 는 SSM 에서 읽어 UPSERT·INSYNC 대기. 배포(remote-deploy.sh)가 스테이징에서 매번 유닛을 깔고 enable 한다(멱등, 바뀌었을 때만 한 번 실행). 내부 어드민 켜기 버튼·콘솔로 켜도 DNS 가 맞춰진다. 로그: `journalctl -u dudoong-staging-dns`
- **Staging Power start**: 켠 뒤 같은 UPSERT 를 한 번 더 한다(이중 안전). 이미 켜져 있어도 start 를 돌리면 DNS 를 지금 IP 로 맞춘다

권한 (둘 다 해당 존의 이 두 이름·A 타입·UPSERT 만):
- GitHub 역할 `dudoong-github-staging-deploy` (infra/github-deploy-role.yml)
- 서버 인스턴스 역할 정책 `dudoong-tls-cert-dns` (infra/tls-cert-access.yml) — 운영·스테이징이 같은 인스턴스 역할(`ec2-docker-log-write-iam`)을 쓰므로 `ec2:SourceInstanceArn` = 스테이징 인스턴스 + IMDSv2(`ec2:RoleDelivery` ≥ 2.0) 조건. 운영 서버의 자격 증명으로는 스테이징 DNS 를 바꿀 수 없다(정책 시뮬레이터 확인). 스테이징 서버가 털리면 스테이징 두 이름의 A 레코드만 바꿀 수 있다 — 스테이징 서버는 이미 그 이름의 `_acme-challenge` TXT 를 고칠 수 있어 위험이 새로 커지지 않는다

조사 결과 (2026-12-12):
- 배포(staging-deploy.yml → scripts/ssm-deploy.sh)는 SSM Run Command + 인스턴스 ID 라 IP 를 쓰지 않는다
- HTTPS 인증서는 Let's Encrypt **DNS-01**(scripts/tls-cert.sh, Route 53 TXT) — IP 와 무관
- 보안 그룹: 80·443 은 0.0.0.0/0, 22 는 관리자 집 IP /32 — 서버 IP 와 무관
- 운영 → 스테이징 헬스체크(내부 어드민)는 VPC **사설 IP** 를 쓴다 — 끄고 켜도 안 바뀐다
- nginx 국내 IP 허용(allow-kr.conf)은 AWS 서울 EC2 대역 전체라 새 퍼블릭 IP 도 들어간다
- 서브넷은 퍼블릭 IP 자동 할당이 켜져 있다
- 실사용(켜진 상태): 루트 6.6GB / 20GB (스왑 파일 2GB, 도커 이미지 1.7GB 포함), user-data 없음(서버 구성은 배포 스크립트가 다 한다)

**꺼져 있는 동안의 A 레코드 (dangling DNS)**: 옛 IP 를 가리키고, 그 IP 는 AWS 가 다른 고객에게 줄 수 있다. 그 사람이 HTTP 검증으로 스테이징 이름의 인증서를 받지 못하게 스테이징 두 이름에 CAA 를 건다 (2026-12-12 적용 완료):

```bash
ZONE=$(aws ssm get-parameter --name /dudoong/infra/hosted-zone-id --query Parameter.Value --output text)
for n in staging.dudoong.com staging-internal-admin.dudoong.com; do
  aws route53 change-resource-record-sets --hosted-zone-id "$ZONE" --change-batch "{\"Changes\":[{\"Action\":\"UPSERT\",\"ResourceRecordSet\":{\"Name\":\"$n.\",\"Type\":\"CAA\",\"TTL\":3600,\"ResourceRecords\":[{\"Value\":\"0 issue \\\"letsencrypt.org; validationmethods=dns-01\\\"\"},{\"Value\":\"0 issuewild \\\";\\\"\"}]}}]}"
done
dig +short CAA staging.dudoong.com   # 0 issue "letsencrypt.org; validationmethods=dns-01" / 0 issuewild ";"
```

- 이름별 CAA 는 그 이름에서 루트(`dudoong.com`) CAA 를 통째로 대신한다 → 루트의 `issuewild ";"` 도 같이 넣었다
- 운영(`dudoong.com`·`internal-admin.dudoong.com`)은 자기 CAA 가 없거나 루트 것이라 영향 없다 (Let's Encrypt·Amazon 발급 그대로)
- 스테이징 인증서는 원래 DNS-01 이라 발급·갱신 방식이 바뀌지 않는다

모든 명령은 AWS CloudShell(관리자 계정, 서울 리전)에서. 퍼블릭 리포라 ID 는 SSM·조회로 얻는다:

```bash
IID=$(aws ssm get-parameter --name /dudoong/infra/staging-instance-id --query Parameter.Value --output text)
```

### ① 권한 스택 갱신 (영향 없음)

PR 브랜치 템플릿으로 스택 2개를 갱신한다 — 머지 전에 해야 ③의 첫 실행이 권한 오류 없이 돈다.

```bash
git clone -b chore/146-staging-eip-disk https://github.com/Gosrock/DuDoong-Deploy.git && cd DuDoong-Deploy
cf() { aws cloudformation deploy --stack-name "$1" --template-file "infra/$2" --capabilities CAPABILITY_NAMED_IAM; }
cf dudoong-github-deploy-role github-deploy-role.yml   # Staging Power: 스테이징 A 레코드 UPSERT + GetChange
cf dudoong-tls-cert-access    tls-cert-access.yml      # 스테이징 서버: 자기 A 레코드 UPSERT + 존 ID 읽기
```

### ② PR 머지 (운영·스테이징 배포가 돈다)

`scripts/` 가 바뀌어 Deployment 가 돈다. 스테이징이 꺼져 있으면 스테이징은 건너뛰고, 운영은 승인 뒤 같은 이미지로 compose 를 다시 맞출 뿐이다(앱 버전 변화 없음). 운영 서버에는 유닛을 깔지 않는다.

### ③ 배포로 유닛 설치 (스테이징 몇 분 중단 — 켜져 있지 않으면 켜는 동안)

Actions → **Staging Power** → `start` (꺼져 있으면 켜고, 켜져 있으면 DNS 맞추고 배포). 배포 로그에 `== 부팅 DNS 갱신 유닛 설치 — 한 번 실행` 이 나오고 실패 문구가 없으면 된다.

### ④ 재부팅으로 자가 갱신 확인 (스테이징 2~3분 중단)

Staging Power 를 거치지 않고 켜서 서버 혼자 DNS 를 맞추는지 본다. 이때는 EIP 가 아직 붙어 있어 IP 는 그대로다 — 유닛·권한이 도는지만 확인한다.

```bash
aws ec2 stop-instances --instance-ids "$IID" && aws ec2 wait instance-stopped --instance-ids "$IID"
aws ec2 start-instances --instance-ids "$IID" && aws ec2 wait instance-running --instance-ids "$IID"
sleep 120
CID=$(aws ssm send-command --instance-ids "$IID" --document-name AWS-RunShellScript \
  --parameters 'commands=["systemctl is-active dudoong-staging-dns","journalctl -u dudoong-staging-dns -b --no-pager -o cat | tail -3"]' \
  --query Command.CommandId --output text)
sleep 5; aws ssm get-command-invocation --command-id "$CID" --instance-id "$IID" --query StandardOutputContent --output text
# active + "스테이징 DNS 갱신 완료(INSYNC)" 이면 된다
aws route53 list-resource-record-sets --hosted-zone-id "$ZONE" \
  --query "ResourceRecordSets[?Type=='A' && contains(Name,'staging')].[Name,TTL,ResourceRecords[0].Value]" --output table
```

### ⑤ EIP 연결 해제 · 반납 (스테이징 1~3분 접속 불가)

스테이징이 **켜진 상태**에서 한다. 해제하면 인스턴스가 곧 새 퍼블릭 IP 를 받는다. 재부팅이 아니라 유닛이 돌지 않으므로 DNS 는 직접 맞춘다.

```bash
ALLOC=$(aws ssm get-parameter --name /dudoong/infra/staging-eip-allocation-id --query Parameter.Value --output text)
ASSOC=$(aws ec2 describe-addresses --allocation-ids "$ALLOC" --query 'Addresses[0].AssociationId' --output text)
aws ec2 disassociate-address --association-id "$ASSOC"
# 새 퍼블릭 IP 확인 (몇십 초 걸릴 수 있다). None 이면 반납하지 말고 다시 연결: aws ec2 associate-address --allocation-id "$ALLOC" --instance-id "$IID"
aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
# DNS 를 새 IP 로: 서버 유닛을 다시 돌린다 (또는 Actions → Staging Power → start)
aws ssm send-command --instance-ids "$IID" --document-name AWS-RunShellScript \
  --parameters 'commands=["systemctl restart dudoong-staging-dns && journalctl -u dudoong-staging-dns -n 1 --no-pager -o cat"]' --query Command.CommandId --output text
```

https://staging.dudoong.com 접속 확인 뒤 반납:

```bash
aws ec2 release-address --allocation-id "$ALLOC"
aws ssm delete-parameter --name /dudoong/infra/staging-eip-allocation-id
```

반납한 EIP 는 되찾을 수 없다고 보고 진행한다. 반납 뒤 스테이징 SSH 는 매번 바뀌는 IP 로 붙는다(평소엔 SSM 으로 충분).

### ⑥ 루트 디스크 20GB → 10GB (스테이징 10~20분 중단, Redis 세션 초기화)

EBS 는 줄일 수 없다. 방법 비교:
- **같은 AMI 로 새 인스턴스**: 인스턴스 ID 가 바뀐다 → SSM `staging-instance-id` 와 이를 읽는 스택 4개(github-deploy-role·server-env-access·staging-control·tls-cert-access) 재배포, 운영 `.env` 의 `STAGING_INSTANCE_ID` 수정 + 운영 백엔드 재배포, 보안 그룹·인스턴스 역할·키·CPU 크레딧 unlimited·IMDSv2 필수 재설정까지 필요하다
- **10GB 새 볼륨에 rsync**: 인스턴스 ID 는 유지되지만 UEFI 파티션(`/boot/efi`)·라벨(`cloudimg-rootfs`)·부트로더를 손으로 맞춰야 해서 실수하면 부팅이 안 된다
- **채택 — AMI 스냅샷으로 만든 10GB 볼륨으로 루트 교체**(create-replace-root-volume-task `--volume-id`): 인스턴스 ID·네트워크 인터페이스·사설 IP·퍼블릭 IP·인스턴스 역할·보안 그룹이 그대로다. 새 루트는 깨끗한 Ubuntu 라 cloud-init 이 첫 부팅에서 파티션을 10GB 로 늘리고 키를 넣는다. user-data 가 없고 서버 구성(docker·docker-compose·스왑 2GB·.env·인증서·cron·이미지)은 배포 스크립트(remote-deploy.sh → docker-install.sh·fetch-env.sh·tls-cert.sh)가 전부 하므로, 교체 뒤 Staging Power start 한 번이면 재구성된다
  - `--image-id` 로 교체하면 크기가 "AMI 와 현재 루트 중 큰 쪽"(20GB)이 돼서 쓰지 않는다

용량: 새 루트 예상 사용량은 OS 약 2.5GB + 스왑 2GB + 이미지 1.7GB ≈ 6.2GB, 새 버전 이미지를 받는 동안 잠깐 +1.7GB → 10GB 안에 들어간다.

스테이징이 **켜진 상태**에서 (교체 작업이 자동으로 재부팅한다):

```bash
AZ=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].Placement.AvailabilityZone' --output text)
AMI=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].ImageId' --output text)
OLD=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].BlockDeviceMappings[0].Ebs.VolumeId' --output text)
SNAP=$(aws ec2 describe-images --image-ids "$AMI" --query 'Images[0].BlockDeviceMappings[0].Ebs.SnapshotId' --output text)
echo "AMI=$AMI SNAP=$SNAP OLD=$OLD AZ=$AZ"   # 기록해 둔다 (되돌릴 때 OLD 필요)

NEW=$(aws ec2 create-volume --availability-zone "$AZ" --snapshot-id "$SNAP" --size 10 --volume-type gp3 \
  --tag-specifications 'ResourceType=volume,Tags=[{Key=Name,Value=dudoong-staging-root}]' --query VolumeId --output text)
aws ec2 wait volume-available --volume-ids "$NEW"

# 옛 볼륨은 지우지 않는다(--delete-replaced-root-volume 안 씀) — 되돌리기용
TASK=$(aws ec2 create-replace-root-volume-task --instance-id "$IID" --volume-id "$NEW" \
  --query ReplaceRootVolumeTask.ReplaceRootVolumeTaskId --output text)
aws ec2 describe-replace-root-volume-tasks --replace-root-volume-task-ids "$TASK" --query 'ReplaceRootVolumeTasks[0].TaskState' --output text  # succeeded 까지 반복
```

- TRIM 설정이 달라 교체가 거절되면(`TrimOnAttach`/`TrimState` 불일치) 새 볼륨을 지우고(`aws ec2 delete-volume --volume-id "$NEW"`) 진행을 멈춘다 — 그때는 새 인스턴스 방식을 다시 검토한다
- `succeeded` 뒤 Actions → **Staging Power** → `start` (이미 켜져 있음 → DNS 재확인 + 배포). 첫 배포는 docker 설치·이미지 받기·인증서 새 발급 때문에 평소보다 오래 걸린다(10분 안팎). SSM 에이전트는 Ubuntu AMI 에 들어 있다
- 확인:

```bash
aws ssm send-command --instance-ids "$IID" --document-name AWS-RunShellScript \
  --parameters 'commands=["df -h /","sudo docker system df","swapon --show","sudo cat /etc/cron.d/dudoong-tls"]' \
  --query Command.CommandId --output text
# → aws ssm get-command-invocation --command-id <위 ID> --instance-id "$IID" --query StandardOutputContent --output text
```

- SSH 로 붙으면 호스트 키가 바뀌어 경고가 난다 — `ssh-keygen -R <IP>` 후 접속
- 되돌리기: `aws ec2 create-replace-root-volume-task --instance-id "$IID" --volume-id "$OLD"` (켜진 상태에서)
- 며칠 써 보고 문제없으면 옛 20GB 볼륨 삭제: `aws ec2 delete-volume --volume-id "$OLD"` (지우기 전까지 요금이 계속 나온다)
