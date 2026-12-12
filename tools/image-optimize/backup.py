#!/usr/bin/env python3
"""dudoong 버킷 이미지를 백업 버킷에 같은 키로 서버 측 복사한다 (Deploy #145 1단계).

- 스토리지 클래스 GLACIER_IR, 메타데이터(Content-Type 등)는 원본 그대로(MetadataDirective=COPY)
- 백업 버킷에 같은 키가 이미 있으면 절대 다시 복사하지 않는다 (변환본으로 원본 백업을 덮어쓰지 않게)
- 끝나면 접두어별 개수·바이트 합을 두 버킷에서 다시 세어 대조한다.
  크기가 다른 키 중 원본 쪽에 dd-optimized 가 붙은 것은 "변환됨"으로, 나머지는 "불일치"로 센다

사용법:
  AWS_PROFILE=dudoong-infra-admin python3 backup.py --prefix production/ --prefix staging/
  AWS_PROFILE=dudoong-infra-admin python3 backup.py --prefix staging/ --verify-only
"""
import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import boto3
from botocore.config import Config

REGION = "ap-northeast-2"


def list_objects(s3, bucket, prefix):
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            out[o["Key"]] = (o["Size"], o.get("StorageClass", "STANDARD"))
    return out


def copy_one(s3, src_bucket, dst_bucket, key):
    s3.copy_object(
        Bucket=dst_bucket,
        Key=key,
        CopySource={"Bucket": src_bucket, "Key": key},
        StorageClass="GLACIER_IR",
        MetadataDirective="COPY",
    )
    return key


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="dudoong")
    ap.add_argument("--dst", default="dudoong-image-originals")
    ap.add_argument("--prefix", action="append", required=True)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args()

    s3 = boto3.client("s3", region_name=REGION, config=Config(max_pool_connections=args.workers + 4,
                                                             retries={"max_attempts": 10, "mode": "adaptive"}))
    failed = 0
    for prefix in args.prefix:
        src = list_objects(s3, args.src, prefix)
        if not args.verify_only:
            dst = list_objects(s3, args.dst, prefix)
            todo = [k for k in src if k not in dst]
            print(f"{prefix}: 원본 {len(src)}개, 복사할 것 {len(todo)}개", flush=True)
            with ThreadPoolExecutor(args.workers) as ex:
                futs = {ex.submit(copy_one, s3, args.src, args.dst, k): k for k in todo}
                for i, f in enumerate(as_completed(futs), 1):
                    try:
                        f.result()
                    except Exception as e:  # noqa: BLE001 - 실패 키는 모아서 보고
                        failed += 1
                        print(f"실패 {futs[f]}: {e}", file=sys.stderr, flush=True)
                    if i % 500 == 0:
                        print(f"  {i}/{len(todo)}", flush=True)
        dst = list_objects(s3, args.dst, prefix)
        missing = [k for k in src if k not in dst]
        differ = [k for k, (size, _) in src.items() if k in dst and dst[k][0] != size]
        with ThreadPoolExecutor(args.workers) as ex:
            flags = list(ex.map(lambda k: bool(s3.head_object(Bucket=args.src, Key=k)
                                               .get("Metadata", {}).get("dd-optimized")), differ))
        optimized = sum(flags)
        mismatch = [k for k, f in zip(differ, flags) if not f]
        classes = {}
        for _, (_, c) in dst.items():
            classes[c] = classes.get(c, 0) + 1
        print(f"대조 {prefix}\t원본 {len(src)}개 {sum(s for s, _ in src.values())}B"
              f"\t백업 {len(dst)}개 {sum(s for s, _ in dst.values())}B"
              f"\t백업 없음 {len(missing)}\t변환됨 {optimized}\t불일치 {len(mismatch)}"
              f"\t백업 클래스 {classes}", flush=True)
        for k in missing[:20] + mismatch[:20]:
            print(f"  확인 필요 {k}", flush=True)
        failed += len(missing) + len(mismatch)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
