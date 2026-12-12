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
EIP 를 반납하면 켤 때마다 퍼블릭 IP 가 바뀌므로, **Staging Power start** 가 켠 뒤 `staging.dudoong.com`·`staging-internal-admin.dudoong.com` A 레코드(TTL 60)를 새 IP 로 UPSERT 하고 INSYNC 까지 기다린다.

조사 결과 (2026-12-12):
- 배포(staging-deploy.yml → scripts/ssm-deploy.sh)는 SSM Run Command + 인스턴스 ID 라 IP 를 쓰지 않는다
- HTTPS 인증서는 Let's Encrypt **DNS-01**(scripts/tls-cert.sh, Route 53 TXT) — IP 와 무관
- 보안 그룹: 80·443 은 0.0.0.0/0, 22 는 관리자 집 IP /32 — 서버 IP 와 무관
- 운영 → 스테이징 헬스체크(내부 어드민)는 VPC **사설 IP** 를 쓴다 — 끄고 켜도 안 바뀐다
- nginx 국내 IP 허용(allow-kr.conf)은 AWS 서울 EC2 대역 전체라 새 퍼블릭 IP 도 들어간다
- 서브넷은 퍼블릭 IP 자동 할당이 켜져 있다
- 실사용(켜진 상태): 루트 6.6GB / 20GB (스왑 파일 2GB, 도커 이미지 1.7GB 포함), user-data 없음(서버 구성은 배포 스크립트가 다 한다)

**주의 — 남는 틈**
- 내부 어드민의 "스테이징 켜기" 버튼(백엔드 StagingServerClient)과 콘솔에서 켜면 DNS 를 고치지 않는다. EIP 반납 뒤에는 **Actions → Staging Power → start** 로 켠다. 다른 방법으로 켰다면 이어서 start 를 한 번 더 돌리면(이미 켜져 있어도) DNS 만 맞추고 배포한다
- 꺼져 있는 동안 A 레코드는 옛 IP 를 가리킨다. 그 IP 는 AWS 가 다른 고객에게 줄 수 있다 (dangling DNS). 접속하면 남의 서버로 갈 수 있으니 꺼진 스테이징 주소는 쓰지 않는다

모든 명령은 AWS CloudShell(관리자 계정, 서울 리전)에서. 퍼블릭 리포라 ID 는 SSM·조회로 얻는다:

```bash
IID=$(aws ssm get-parameter --name /dudoong/infra/staging-instance-id --query Parameter.Value --output text)
```

### ① 권한 스택 갱신 (영향 없음)

PR 브랜치 템플릿으로 `dudoong-github-deploy-role` 스택만 갱신한다 (Staging Power 역할에 스테이징 A 레코드 2개 UPSERT + GetChange 추가).

```bash
git clone -b chore/146-staging-eip-disk https://github.com/Gosrock/DuDoong-Deploy.git && cd DuDoong-Deploy
aws cloudformation deploy --stack-name dudoong-github-deploy-role \
  --template-file infra/github-deploy-role.yml --capabilities CAPABILITY_NAMED_IAM
```

### ② PR 머지 (영향 없음)

`infra/**`·`staging-power.yml` 만 바뀌어 Deployment 는 돌지 않는다.

### ③ 끄기 · 켜기로 DNS 갱신 확인 (스테이징 몇 분 중단)

Actions → **Staging Power** → `stop` → `start`. start 로그에 `DNS 갱신 완료(INSYNC)` 가 나오고 deploy job 이 통과하면 된다.
이때는 EIP 가 아직 붙어 있어 IP 는 그대로다 — 권한·명령이 동작하는지만 확인한다.

```bash
aws route53 list-resource-record-sets \
  --hosted-zone-id "$(aws ssm get-parameter --name /dudoong/infra/hosted-zone-id --query Parameter.Value --output text)" \
  --query "ResourceRecordSets[?Type=='A' && contains(Name,'staging')].[Name,TTL,ResourceRecords[0].Value]" --output table
```

### ④ EIP 연결 해제 · 반납 (스테이징 1~3분 접속 불가)

스테이징이 **켜진 상태**에서 한다. 해제하면 인스턴스가 곧 새 퍼블릭 IP 를 받는다.

```bash
ALLOC=$(aws ssm get-parameter --name /dudoong/infra/staging-eip-allocation-id --query Parameter.Value --output text)
ASSOC=$(aws ec2 describe-addresses --allocation-ids "$ALLOC" --query 'Addresses[0].AssociationId' --output text)
aws ec2 disassociate-address --association-id "$ASSOC"
# 새 퍼블릭 IP 확인 (몇십 초 걸릴 수 있다). None 이면 반납하지 말고 다시 연결: aws ec2 associate-address --allocation-id "$ALLOC" --instance-id "$IID"
aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
```

곧바로 Actions → **Staging Power** → `start` (이미 켜져 있어도 DNS 를 새 IP 로 맞추고 배포한다). https://staging.dudoong.com 접속 확인 뒤 반납:

```bash
aws ec2 release-address --allocation-id "$ALLOC"
aws ssm delete-parameter --name /dudoong/infra/staging-eip-allocation-id
```

반납한 EIP 는 되찾을 수 없다고 보고 진행한다. 반납 뒤 스테이징 SSH 는 매번 바뀌는 IP 로 붙는다(평소엔 SSM 으로 충분).

### ⑤ 루트 디스크 20GB → 10GB (스테이징 10~20분 중단, Redis 세션 초기화)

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
