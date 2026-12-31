#!/bin/bash
# 서버에서 실행되는 배포 (SSM Run Command → ubuntu 사용자). Deploy #50
# 사용: bash remote-deploy.sh <prod|staging> <내려받은 소스 디렉터리>
# 예전 SSH 배포(rsync → fetch-env → tls-cert → compose → 헬스체크)와 같은 순서다.
set -euo pipefail

NAME="${1:-}"; SRC="${2:-}"
DIR="$HOME/srv/ubuntu"
case "$NAME" in
  prod)    COMPOSE=docker-compose.prod.yml ;;
  staging) COMPOSE=docker-compose.staging.yml ;;
  *) echo "사용: remote-deploy.sh <prod|staging> <소스 디렉터리>"; exit 1 ;;
esac
[ -f "$SRC/$COMPOSE" ] || { echo "소스가 없다: $SRC"; exit 1; }

echo "== 소스 반영 ($NAME)"
mkdir -p "$DIR"
# .env 는 fetch-env.sh 가 SSM 에서 만든다 — 소스에 없으니 지우지 않게 제외
rsync -a --delete --exclude .env "$SRC"/ "$DIR"/

sh "$DIR/docker-install.sh"
sh "$DIR/scripts/fetch-env.sh" "$NAME"
sh "$DIR/scripts/tls-cert.sh" "$NAME"

# 스테이징: 부팅 때 DNS 를 자기 퍼블릭 IP 로 맞추는 유닛을 깔고 enable (Deploy #146, 멱등).
# 바뀌었을 때만 한 번 실행해 권한·동작을 확인한다. 실패해도 배포는 계속한다 (Staging Power start 가 DNS 를 맞춘다)
if [ "$NAME" = staging ]; then
  UNIT=/etc/systemd/system/dudoong-staging-dns.service
  if ! sudo cmp -s "$DIR/scripts/dudoong-staging-dns.service" "$UNIT"; then
    sudo install -m 644 "$DIR/scripts/dudoong-staging-dns.service" "$UNIT"
    sudo systemctl daemon-reload
    sudo systemctl enable dudoong-staging-dns.service
    echo "== 부팅 DNS 갱신 유닛 설치 — 한 번 실행"
    sudo systemctl restart dudoong-staging-dns.service \
      || { echo "부팅 DNS 갱신 실패 (배포는 계속):"; sudo journalctl -u dudoong-staging-dns -n 5 --no-pager -o cat; }
  fi
  sudo systemctl is-enabled --quiet dudoong-staging-dns.service || sudo systemctl enable dudoong-staging-dns.service
fi

# 스테이징: 디스크 스왑 앞에 메모리 압축(zswap)을 둔다. 밀려난 메모리를 디스크 대신 압축해 메모리에 둬 멈춤을 줄인다.
# 부팅 때마다 풀리는 값이라 유닛으로 켠다 (멱등). 실패해도 배포는 계속한다.
# 끄기: sudo systemctl disable dudoong-staging-zswap 뒤 재부팅 (이 블록도 지워야 다음 배포에서 다시 켜지지 않는다)
if [ "$NAME" = staging ]; then
  ZUNIT=/etc/systemd/system/dudoong-staging-zswap.service
  { sudo install -m 644 "$DIR/scripts/dudoong-staging-zswap.service" "$ZUNIT" && sudo systemctl daemon-reload; } \
    || echo "zswap 유닛 설치 실패 (배포는 계속)"
  sudo systemctl enable --quiet dudoong-staging-zswap.service || echo "zswap 유닛 enable 실패 (배포는 계속)"
  sudo systemctl restart dudoong-staging-zswap.service || echo "zswap 켜기 실패 (배포는 계속)"
fi

# 운영 이미지는 ECR 비공개 저장소에서 받는다 (Deploy #59). compose 의 ${ECR_REGISTRY} 로 넘긴다
REGISTRY=$(sh "$DIR/scripts/ecr-login.sh")

echo "== docker-compose up"
sudo env ECR_REGISTRY="$REGISTRY" docker-compose -f "$DIR/$COMPOSE" pull -q
sudo env ECR_REGISTRY="$REGISTRY" docker-compose -f "$DIR/$COMPOSE" --env-file "$DIR/.env" up -d
sudo docker system prune --all -f > /dev/null

echo "== 헬스체크 (최대 10분)"
for i in $(seq 1 60); do
  code=$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' http://localhost/api/v1/examples/health || true)
  echo "try $i: $code"
  [ "$code" = "200" ] && break
  sleep 10
done
if [ "$code" != "200" ]; then
  echo "$NAME health check failed"
  sudo docker ps --format '{{.Names}}\t{{.Status}}'
  exit 1
fi

# front v2(Next standalone)는 루프백 3000 의 /healthz 로 본다 (Deploy #92). v1 front(dudoong-ticket)에는 이 경로가 없어 건너뛴다
if grep -q 'dudoong-front:' "$DIR/$COMPOSE"; then
  echo "== front 헬스체크 (최대 2분)"
  for i in $(seq 1 12); do
    fcode=$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:3000/healthz || true)
    echo "front try $i: $fcode"
    [ "$fcode" = "200" ] && exit 0
    sleep 10
  done
  echo "$NAME front health check failed"
  sudo docker ps --format '{{.Names}}\t{{.Status}}'
  exit 1
fi
