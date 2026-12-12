#!/usr/bin/env python3
"""dudoong 버킷의 큰 이미지를 같은 키에 줄여서 덮어쓴다 (Deploy #145).

규칙
- 대상: 0.6MB 초과이거나 가로 1600px 초과
- 불투명: 가로 최대 1600px(비율 유지, 확대 안 함), JPEG q80 progressive, Content-Type image/jpeg
- 실제 투명 픽셀이 있음: 가로 최대 1600px, PNG 팔레트(256색) 압축, Content-Type image/png
- EXIF 회전을 반영하고 회전 정보(EXIF)는 저장하지 않는다
- 덮어쓰기: 같은 키, public-read, x-amz-meta-dd-optimized=1, 원래 메타데이터 유지
- 건너뜀: dd-optimized 이미 있음 / 대상 아님 / 변환본이 원본 이상 / 백업 버킷에 같은 원본이 없음 / 움직이는 이미지
- 덮어쓸 때 IfMatch(원본 ETag)를 걸어, 읽은 뒤 누가 바꾼 객체는 덮어쓰지 않는다

사용법
  AWS_PROFILE=dudoong-infra-admin python3 -I optimize.py --prefix staging/ --dry-run --csv out.csv
  AWS_PROFILE=dudoong-infra-admin python3 -I optimize.py --keys-file keys.txt --csv out.csv --work-dir ./dl
옵션
  --prefix P      버킷에서 P로 시작하는 키 전부 (여러 번 줄 수 있음)
  --keys-file F   한 줄에 키 하나
  --limit N       변환을 시도할 대상 수 상한
  --dry-run       내려받아 변환까지만 하고 올리지 않는다 (CSV에는 예상 결과가 남는다)
  --workers N     동시에 처리할 수 (기본 3, 큰 PNG 한 장이 수 GB 메모리를 쓴다)
"""
import argparse
import csv
import io
import os
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from PIL import Image, ImageFile

REGION = "ap-northeast-2"
SIZE_LIMIT = 600 * 1024  # 0.6MB
MAX_WIDTH = 1600
JPEG_QUALITY = 80
HEADER_BYTES = 256 * 1024  # 작은 파일은 앞부분만 받아 해상도를 본다

Image.MAX_IMAGE_PIXELS = None  # 2억 픽셀 이상 원본도 연다 (압축 폭탄 경고 끔, 신뢰하는 내부 버킷)
ImageFile.LOAD_TRUNCATED_IMAGES = False

# EXIF Orientation → 적용할 변환
ORIENT_OPS = {
    2: [Image.Transpose.FLIP_LEFT_RIGHT],
    3: [Image.Transpose.ROTATE_180],
    4: [Image.Transpose.FLIP_TOP_BOTTOM],
    5: [Image.Transpose.TRANSPOSE],
    6: [Image.Transpose.ROTATE_270],
    7: [Image.Transpose.TRANSVERSE],
    8: [Image.Transpose.ROTATE_90],
}

FIELDS = ["key", "bytes_before", "bytes_after", "res_before", "res_after",
          "format_before", "format_after", "opaque", "result", "detail"]


def image_size_from_header(s3, bucket, key):
    """앞부분만 받아 (가로, 세로, orientation) 을 읽는다. 실패하면 None."""
    try:
        body = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes=0-{HEADER_BYTES - 1}")["Body"].read()
        with Image.open(io.BytesIO(body)) as im:
            w, h = im.size
            o = im.getexif().get(0x0112, 1)
        return (h, w) if o in (5, 6, 7, 8) else (w, h)
    except Exception:  # noqa: BLE001 - 헤더만으로 못 읽으면 통째로 받아 판단
        return None


def has_real_alpha(im):
    """실제로 투명한 픽셀이 하나라도 있는지."""
    if im.mode in ("RGBA", "LA"):
        return im.getextrema()[-1][0] < 255
    if im.mode == "PA" or (im.mode == "P" and "transparency" in im.info):
        return im.convert("RGBA").getextrema()[-1][0] < 255
    if im.mode in ("I;16", "I", "F", "RGB", "L", "CMYK", "YCbCr", "1", "P"):
        return False
    return "transparency" in im.info


def convert(path):
    """원본 파일 → (bytes, content_type, fmt_before, res_before, res_after, opaque)."""
    with Image.open(path) as src:
        fmt = src.format
        if getattr(src, "n_frames", 1) > 1:
            raise SkipError("skip-animated")
        orient = src.getexif().get(0x0112, 1)
        w0, h0 = src.size
        disp_w, disp_h = (h0, w0) if orient in (5, 6, 7, 8) else (w0, h0)
        # 화면 기준 가로 1600 에 맞춘 저장 방향 크기
        scale = min(1.0, MAX_WIDTH / disp_w)
        tw, th = max(1, round(w0 * scale)), max(1, round(h0 * scale))
        if fmt == "JPEG" and scale < 1:
            src.draft("RGB", (tw, th))  # JPEG 은 DCT 축소로 디코딩해 메모리를 아낀다
        icc = src.info.get("icc_profile")
        src_mode = src.mode
        im = src
        im.load()
        opaque = not has_real_alpha(im)
        if src_mode == "CMYK":
            icc = None  # CMYK 프로파일은 RGB 결과물에 붙이면 안 된다
        # 큰 원본을 통째로 복사하지 않도록, 색 공간 변환은 줄인 뒤에 한다
        if im.mode not in ("RGB", "RGBA", "L", "LA"):
            im = im.convert("RGB" if opaque else "RGBA")
        if im.size != (tw, th):
            factor = min(im.size[0] // tw, im.size[1] // th)
            if factor >= 2:
                im = im.reduce(factor)  # 큰 원본은 먼저 정수배로 줄여 메모리·시간을 줄인다
            im = im.resize((tw, th), Image.Resampling.LANCZOS)
        if opaque and im.mode in ("RGBA", "LA"):
            im = im.convert("RGB" if im.mode == "RGBA" else "L")
        elif not opaque and im.mode != "RGBA":
            im = im.convert("RGBA")
        for op in ORIENT_OPS.get(orient, []):
            im = im.transpose(op)
        out = io.BytesIO()
        if opaque:
            kw = {"quality": JPEG_QUALITY, "optimize": True, "progressive": True, "subsampling": "4:2:0"}
            if icc:
                kw["icc_profile"] = icc
            im.save(out, "JPEG", **kw)
            ctype, fmt_after = "image/jpeg", "JPEG"
        else:
            q = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
            q.save(out, "PNG", optimize=True)
            ctype, fmt_after = "image/png", "PNG-P"
        return out.getvalue(), ctype, fmt, f"{disp_w}x{disp_h}", f"{im.size[0]}x{im.size[1]}", opaque, fmt_after


class SkipError(Exception):
    pass


def process(s3, args, key, budget):
    row = {"key": key}
    try:
        head = s3.head_object(Bucket=args.bucket, Key=key)
    except ClientError as e:
        return {**row, "result": "error-head", "detail": str(e)}
    size, etag, meta = head["ContentLength"], head["ETag"], head.get("Metadata", {})
    row["bytes_before"] = size
    if meta.get("dd-optimized"):
        return {**row, "result": "skip-already"}
    if size <= SIZE_LIMIT:
        dims = image_size_from_header(s3, args.bucket, key)
        if dims and dims[0] <= MAX_WIDTH:
            return {**row, "res_before": f"{dims[0]}x{dims[1]}", "result": "skip-small"}
    if not budget.take():
        return None  # --limit 도달
    # 백업 버킷에 같은 원본이 있어야만 덮어쓴다
    try:
        b = s3.head_object(Bucket=args.backup_bucket, Key=key)
        if b["ContentLength"] != size or b["ETag"] != etag:
            return {**row, "result": "skip-no-backup", "detail": "백업과 크기/ETag 다름"}
    except ClientError:
        return {**row, "result": "skip-no-backup", "detail": "백업 없음"}

    fd, path = tempfile.mkstemp(dir=args.work_dir)
    os.close(fd)
    try:
        s3.download_file(args.bucket, key, path)
        try:
            data, ctype, fmt, res0, res1, opaque, fmt1 = convert(path)
        except SkipError as e:
            return {**row, "result": str(e)}
        except Exception as e:  # noqa: BLE001 - 이미지가 아니거나 깨진 파일
            return {**row, "result": "skip-unreadable", "detail": repr(e)[:200]}
        row.update(bytes_after=len(data), res_before=res0, res_after=res1,
                   format_before=fmt, format_after=fmt1, opaque=int(opaque))
        if len(data) >= size:
            return {**row, "result": "skip-larger"}
        if args.dry_run:
            return {**row, "result": "dry-run"}
        new_meta = {**meta, "dd-optimized": "1"}
        s3.put_object(Bucket=args.bucket, Key=key, Body=data, ContentType=ctype, ACL="public-read",
                      Metadata=new_meta, IfMatch=etag)
        return {**row, "result": "optimized"}
    except ClientError as e:
        return {**row, "result": "error", "detail": str(e)[:200]}
    finally:
        os.remove(path)


class Budget:
    def __init__(self, limit):
        self.left, self.lock = limit, threading.Lock()

    def take(self):
        with self.lock:
            if self.left is None:
                return True
            if self.left <= 0:
                return False
            self.left -= 1
            return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bucket", default="dudoong")
    ap.add_argument("--backup-bucket", default="dudoong-image-originals")
    ap.add_argument("--prefix", action="append", default=[])
    ap.add_argument("--keys-file")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--work-dir", default=None, help="원본을 잠시 내려받을 폴더 (처리 뒤 바로 지움)")
    args = ap.parse_args()
    if not args.prefix and not args.keys_file:
        ap.error("--prefix 나 --keys-file 중 하나는 필요하다")
    if args.work_dir:
        os.makedirs(args.work_dir, exist_ok=True)

    s3 = boto3.client("s3", region_name=REGION, config=Config(max_pool_connections=args.workers * 2 + 4,
                                                             retries={"max_attempts": 10, "mode": "adaptive"}))
    keys = []
    if args.keys_file:
        with open(args.keys_file) as f:
            keys += [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    for p in args.prefix:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=args.bucket, Prefix=p):
            keys += [o["Key"] for o in page.get("Contents", []) if not o["Key"].endswith("/")]
    keys = list(dict.fromkeys(keys))
    print(f"키 {len(keys)}개, dry-run={args.dry_run}", flush=True)

    budget = Budget(args.limit)
    counts, lock = {}, threading.Lock()
    with open(args.csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()

        def run(k):
            r = process(s3, args, k, budget)
            if r is None:
                return
            with lock:
                w.writerow(r)
                f.flush()
                counts[r["result"]] = counts.get(r["result"], 0) + 1
                if r["result"] in ("optimized", "dry-run"):
                    print(f"{r['result']} {k} {r['bytes_before']}→{r['bytes_after']} "
                          f"{r['res_before']}→{r['res_after']} {r['format_after']}", flush=True)
                elif r["result"].startswith(("error", "skip-no-backup", "skip-unreadable")):
                    print(f"{r['result']} {k} {r.get('detail', '')}", file=sys.stderr, flush=True)

        with ThreadPoolExecutor(args.workers) as ex:
            list(ex.map(run, keys))
    print("결과:", counts, flush=True)
    sys.exit(1 if any(k.startswith("error") for k in counts) else 0)


if __name__ == "__main__":
    main()
