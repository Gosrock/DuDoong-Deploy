#!/usr/bin/env bash
# 자동 축소 Lambda 빌드·배포 (Deploy #145). 리포 루트에서:
#   AWS_PROFILE=dudoong-infra-admin bash tools/image-optimize/lambda/deploy.sh
# 1) Pillow(arm64, Python 3.12) + handler.py + optimize.py 를 zip 으로 묶어 CODE_BUCKET 에 올리고
# 2) 스택 dudoong-image-optimize 를 배포한 뒤
# 3) bucket_notify.py 로 이미지 버킷 알림(PREFIXES, 기본 production/·staging/)을 기존 설정과 합쳐 붙인다
set -euo pipefail
export AWS_REGION=ap-northeast-2 AWS_DEFAULT_REGION=ap-northeast-2
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
CODE_BUCKET=${CODE_BUCKET:-dudoong-image-originals}
PILLOW_VERSION=${PILLOW_VERSION:-12.2.0}
DISTRIBUTION_ID=${DISTRIBUTION_ID:-}   # asset.dudoong.com 배포 ID. 퍼블릭 리포라 여기 적지 않는다
PY=${PY:-python3}
PREFIXES=${PREFIXES:-production/ staging/}   # 시험할 때는 PREFIXES=tmp-optimize-test/

BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
"$PY" -m pip install -q --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 \
  --only-binary=:all: --target "$BUILD/pkg" "pillow==$PILLOW_VERSION"
cp "$HERE/handler.py" "$HERE/../optimize.py" "$BUILD/pkg/"
find "$BUILD/pkg" -name '__pycache__' -prune -exec rm -rf {} +
(cd "$BUILD/pkg" && find . -exec touch -t 202001010000 {} + && find . -type f | LC_ALL=C sort | zip -qX "$BUILD/lambda.zip" -@)
HASH=$(shasum -a 256 "$BUILD/lambda.zip" | cut -c1-16)
KEY="_lambda/image-optimize/$HASH.zip"
aws s3 cp --only-show-errors "$BUILD/lambda.zip" "s3://$CODE_BUCKET/$KEY"
echo "코드 s3://$CODE_BUCKET/$KEY"

aws cloudformation deploy --stack-name dudoong-image-optimize --template-file "$ROOT/infra/image-optimize.yml" \
  --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset \
  --parameter-overrides CodeBucket="$CODE_BUCKET" CodeKey="$KEY" DistributionId="$DISTRIBUTION_ID"

ARN=$(aws cloudformation describe-stacks --stack-name dudoong-image-optimize \
  --query "Stacks[0].Outputs[?OutputKey=='FunctionArn'].OutputValue" --output text)
ARGS=()
for p in $PREFIXES; do ARGS+=(--prefix "$p"); done
"$PY" "$HERE/bucket_notify.py" add --function-arn "$ARN" "${ARGS[@]}"
