"""새로 올라온 이미지를 같은 키에 줄여서 덮어쓰는 Lambda (Deploy #145).

S3 ObjectCreated 이벤트마다 한 객체를 처리한다. 변환 규칙은 optimize.py 의 convert() 를 그대로 쓴다
(가로 최대 1600px, 불투명 → JPEG q80, 실제 투명 → PNG 팔레트, EXIF 회전 반영).

순서
1. HeadObject: dd-optimized 가 있으면 끝 (자기 출력이 다시 부른 이벤트 → 무한 루프 방지)
   이벤트의 ETag 와 지금 ETag 가 다르면 끝 (그 뒤에 다시 올라온 객체는 자기 이벤트로 처리된다)
2. 0.6MB 이하이고 가로 1600px 이하면 끝. 원본이 MAX_SOURCE_BYTES 를 넘으면 끝 (기록만)
3. 내려받기(IfMatch) → JPEG·PNG 만 변환 → 원본 이상이면 끝
4. 원본을 백업 버킷에 같은 키로 복사 (GLACIER_IR, CopySourceIfMatch). 이미 있으면 덮어쓰지 않고,
   같은 크기·ETag 가 아니면 덮어쓰지 않는다. 복사가 실패하면 예외로 끝난다
5. 같은 키에 PutObject(IfMatch=읽은 ETag, public-read, 원래 메타데이터 + dd-optimized=1)
   그 사이 바뀌었거나 지워졌으면(412·404) 덮어쓰지 않고 끝
6. DISTRIBUTION_ID 가 있으면 그 경로 CloudFront 무효화

결과는 한 줄 JSON 으로 남긴다. S3·권한 오류는 예외로 올려 Lambda 재시도·Errors 알람에 잡히게 한다.
"""
import json
import os
import tempfile
import time
import urllib.parse

import boto3
from botocore.exceptions import ClientError
from PIL import Image

import optimize

# optimize.py 는 내부 버킷용이라 픽셀 상한을 껐다. 여기는 누구나 올린 파일이라 다시 건다
# (이 값의 2배를 넘으면 Pillow 가 DecompressionBombError → skip-unreadable)
Image.MAX_IMAGE_PIXELS = 60_000_000

BACKUP_BUCKET = os.environ["BACKUP_BUCKET"]
DISTRIBUTION_ID = os.environ.get("DISTRIBUTION_ID", "")
MAX_SOURCE_BYTES = int(os.environ.get("MAX_SOURCE_BYTES", str(30 * 1024 * 1024)))
CONVERTIBLE = {"JPEG", "PNG"}  # GIF·WebP·HEIC 등은 건드리지 않는다
KEEP_HEADERS = ("CacheControl", "ContentDisposition", "ContentLanguage", "Expires")

s3 = boto3.client("s3")
cloudfront = boto3.client("cloudfront") if DISTRIBUTION_ID else None


def code(e):
    return e.response.get("Error", {}).get("Code", "")


def gone(e):
    return code(e) in ("PreconditionFailed", "NoSuchKey", "404", "412", "ConditionalRequestConflict")


def backup(bucket, key, size, etag):
    """백업 버킷에 이 원본이 있게 한다. 같은 원본이 있거나 새로 복사했으면 None, 아니면 건너뛸 결과."""
    try:
        b = s3.head_object(Bucket=BACKUP_BUCKET, Key=key)
        if b["ContentLength"] == size and b["ETag"] == etag:
            return None
        return "skip-backup-mismatch"  # 같은 키에 다른 원본이 이미 백업돼 있다 → 덮어쓰지 않는다
    except ClientError as e:
        if code(e) not in ("404", "NoSuchKey", "NotFound"):
            raise
    try:
        s3.copy_object(Bucket=BACKUP_BUCKET, Key=key, CopySource={"Bucket": bucket, "Key": key},
                       CopySourceIfMatch=etag, StorageClass="GLACIER_IR", MetadataDirective="COPY")
    except ClientError as e:
        if gone(e):
            return "skip-raced"
        raise
    return None


def process(bucket, key, event_etag):
    row = {"key": key}
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if code(e) in ("404", "NoSuchKey", "NotFound"):
            return {**row, "result": "skip-gone"}
        raise
    size, etag, meta = head["ContentLength"], head["ETag"], head.get("Metadata", {})
    row["bytes_before"] = size
    if meta.get("dd-optimized"):
        return {**row, "result": "skip-already"}
    if event_etag and etag.strip('"') != event_etag.strip('"'):
        return {**row, "result": "skip-stale"}
    if size > MAX_SOURCE_BYTES:
        return {**row, "result": "skip-too-large"}
    if size <= optimize.SIZE_LIMIT:
        dims = optimize.image_size_from_header(s3, bucket, key)
        if dims and dims[0] <= optimize.MAX_WIDTH:
            return {**row, "res_before": f"{dims[0]}x{dims[1]}", "result": "skip-small"}

    fd, path = tempfile.mkstemp(dir="/tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            try:
                body = s3.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"]
            except ClientError as e:
                if gone(e):
                    return {**row, "result": "skip-raced"}
                raise
            for chunk in iter(lambda: body.read(1024 * 1024), b""):
                f.write(chunk)
        try:
            with Image.open(path) as im:
                fmt = im.format
            if fmt not in CONVERTIBLE:
                return {**row, "format_before": fmt, "result": "skip-format"}
            data, ctype, fmt, res0, res1, opaque, fmt1 = optimize.convert(path)
        except optimize.SkipError as e:
            return {**row, "result": str(e)}
        except Exception as e:  # noqa: BLE001 - 이미지가 아니거나 깨졌거나 너무 큰 파일
            return {**row, "result": "skip-unreadable", "detail": repr(e)[:200]}
        row.update(bytes_after=len(data), res_before=res0, res_after=res1,
                   format_before=fmt, format_after=fmt1, opaque=int(opaque))
        if len(data) >= size:
            return {**row, "result": "skip-larger"}
        skipped = backup(bucket, key, size, etag)  # 덮어쓰기 직전에 백업. 실패하면 예외로 끝나 덮어쓰지 않는다
        if skipped:
            return {**row, "result": skipped}
        extra = {h: head[h] for h in KEEP_HEADERS if head.get(h)}
        try:
            s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=ctype, ACL="public-read",
                          Metadata={**meta, "dd-optimized": "1"}, IfMatch=etag, **extra)
        except ClientError as e:
            if gone(e):
                return {**row, "result": "skip-raced"}
            raise
    finally:
        os.remove(path)

    if cloudfront:
        cloudfront.create_invalidation(DistributionId=DISTRIBUTION_ID, InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": ["/" + urllib.parse.quote(key)]},
            "CallerReference": f"dd-optimize-{time.time_ns()}"})
    return {**row, "result": "optimized"}


def handler(event, _context):
    for rec in event.get("Records", []):
        if not rec.get("eventName", "").startswith("ObjectCreated"):
            continue
        bucket = rec["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(rec["s3"]["object"]["key"])
        if key.endswith("/"):
            continue
        row = process(bucket, key, rec["s3"]["object"].get("eTag", ""))
        print(json.dumps(row, ensure_ascii=False), flush=True)
