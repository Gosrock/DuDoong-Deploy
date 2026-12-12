#!/bin/sh
# 스테이징 서버가 부팅할 때 스테이징 도메인 A 레코드를 자기 퍼블릭 IP 로 맞춘다 (Deploy #146)
# - 고정 IP(EIP)를 반납해 켤 때마다 IP 가 바뀐다. 내부 어드민 켜기 버튼·콘솔로 켜도 DNS 가 맞도록 서버가 직접 고친다
#   (Staging Power start 도 같은 UPSERT 를 한다 — 이중 안전)
# - systemd 유닛 dudoong-staging-dns.service 가 network-online 뒤에 root 로 실행한다. 설치·enable 은 remote-deploy.sh
# - 권한: 인스턴스 역할이 스테이징 인스턴스에서 온 요청일 때만 이 두 이름의 A 레코드 UPSERT (infra/tls-cert-access.yml)
# - 서버에 AWS CLI 가 없어서 fetch-env.sh 와 같은 공식 이미지를 쓴다. IP·존 ID 는 출력하지 않는다 (배포 로그는 공개)
set -eu

REGION=ap-northeast-2
IMAGE="public.ecr.aws/aws-cli/aws-cli:2.17.43"
NAMES="staging.dudoong.com staging-internal-admin.dudoong.com"
IMDS=http://169.254.169.254/latest
mask() { sed -E 's/[0-9]{12}/***/g; s/i-[0-9a-f]{8,17}/i-***/g; s/([0-9]{1,3}\.){3}[0-9]{1,3}/x.x.x.x/g; s/Z[0-9A-Z]{10,32}/Z***/g'; }
aws() { docker run --rm --network host "$IMAGE" --region "$REGION" "$@"; }

# 부팅 직후엔 네트워크·도커가 늦을 수 있다 → 최대 5번(약 2분) 다시 시도
try() {
  n=1
  while ! "$@" 2> /tmp/staging-dns.err; do
    [ "$n" -ge 5 ] && { echo "실패: $(head -c 300 /tmp/staging-dns.err | mask)"; return 1; }
    n=$((n + 1)); sleep 20
  done
}

TOKEN=""
public_ip() {
  TOKEN=$(curl -fsS --max-time 5 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')
  IP=$(curl -fsS --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" "$IMDS/meta-data/public-ipv4")
  echo "$IP" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$'
}
try public_ip || { echo "퍼블릭 IP 를 못 읽었다 — DNS 를 그대로 둔다"; exit 1; }

zone() { ZONE=$(aws ssm get-parameter --name /dudoong/infra/hosted-zone-id --query Parameter.Value --output text) && [ -n "$ZONE" ]; }
try zone || exit 1

CHANGES=""
for n in $NAMES; do
  CHANGES="$CHANGES${CHANGES:+,}{\"Action\":\"UPSERT\",\"ResourceRecordSet\":{\"Name\":\"$n.\",\"Type\":\"A\",\"TTL\":60,\"ResourceRecords\":[{\"Value\":\"$IP\"}]}}"
done
BATCH="{\"Comment\":\"staging boot\",\"Changes\":[$CHANGES]}"

upsert() { CHANGE=$(aws route53 change-resource-record-sets --hosted-zone-id "$ZONE" --change-batch "$BATCH" --query ChangeInfo.Id --output text) && [ -n "$CHANGE" ]; }
try upsert || exit 1
try aws route53 wait resource-record-sets-changed --id "$CHANGE" || exit 1
rm -f /tmp/staging-dns.err
echo "스테이징 DNS 갱신 완료(INSYNC): $NAMES → 이 서버 퍼블릭 IP (TTL 60초)"
