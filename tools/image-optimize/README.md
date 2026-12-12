# 공연 이미지 일괄 축소 (Deploy #145)

`dudoong` 버킷의 큰 원본 이미지를 **같은 키에** 줄여서 덮어쓴다. DB와 공연 본문 HTML에 키·주소가 박혀 있어서 키는 바꾸지 않는다.

`dudoong` 버킷은 버전 관리가 꺼져 있다. 덮어쓰면 원본이 사라지므로 **반드시 백업(`backup.py`)을 먼저 하고 대조가 맞는지 본 뒤에** 변환한다. `optimize.py`는 백업 버킷에 같은 크기·ETag 원본이 없으면 그 키를 건너뛴다.

## 준비

```bash
python3 -m venv .venv && .venv/bin/pip install pillow boto3
export AWS_PROFILE=dudoong-infra-admin   # 리전은 스크립트가 ap-northeast-2 로 고정
```

AWS CLI 2.2.x 는 `GLACIER_IR` 을 몰라서 `aws s3 sync --storage-class GLACIER_IR` 이 안 된다. 그래서 백업도 boto3 로 한다.

## 1. 백업 — `backup.py`

`dudoong-image-originals`(비공개, 퍼블릭 액세스 전부 차단, SSE-S3, 버전 관리 끔, 90일 뒤 DEEP_ARCHIVE)에 같은 키로 서버 측 복사한다. 스토리지 클래스는 GLACIER_IR, 메타데이터는 원본 그대로다. 이미 같은 크기로 있는 키는 건너뛰므로 여러 번 돌려도 된다. 끝나면 접두어별 개수·바이트를 대조해 출력하고, 어긋나면 종료 코드 1이다.

```bash
.venv/bin/python -I backup.py --prefix production/ --prefix staging/
.venv/bin/python -I backup.py --prefix production/ --verify-only
```

## 2. 변환 — `optimize.py`

| 항목 | 규칙 |
|---|---|
| 대상 | 0.6MB 초과이거나 가로 1600px 초과 (작은 파일은 앞 256KB 만 받아 해상도를 본다) |
| 불투명 | 가로 최대 1600px(비율 유지, 확대 안 함), JPEG q80 progressive + optimize, `image/jpeg` |
| 실제 투명 픽셀 있음 | 가로 최대 1600px, PNG 256색 팔레트, `image/png` |
| 회전 | EXIF 회전을 픽셀에 반영하고 EXIF 는 저장하지 않는다 |
| 덮어쓰기 | 같은 키, `public-read`, `x-amz-meta-dd-optimized=1`, 원래 메타데이터 유지, `IfMatch`(읽은 원본 ETag) |
| 건너뜀 | `dd-optimized` 있음, 대상 아님, 변환본이 원본 이상, 백업 없음, 움직이는 GIF/WebP, 이미지가 아님 |
| 큰 원본 | 픽셀 상한을 끄고(2억 픽셀 이상도 연다), JPEG 는 DCT 축소 디코딩, 그 밖에는 정수배 `reduce` 후 LANCZOS. 7억 픽셀 PNG 한 장에 수 GB 메모리를 쓰므로 `--workers` 는 작게 둔다 |

mozjpeg 대신 Pillow(libjpeg-turbo) optimize+progressive 를 쓴다.

```bash
# 미리 보기 — 내려받아 변환까지만 하고 올리지 않는다
.venv/bin/python -I optimize.py --prefix staging/ --dry-run --csv staging.csv --work-dir /tmp/dl
# 키 목록으로 실제 변환
.venv/bin/python -I optimize.py --keys-file keys.txt --csv result.csv --work-dir /tmp/dl
# 앞에서 N 개만
.venv/bin/python -I optimize.py --prefix production/event/ --limit 20 --csv try.csv
```

결과 CSV 열: `key, bytes_before, bytes_after, res_before, res_after, format_before, format_after, opaque, result, detail`.
`result` 값: `optimized`, `dry-run`, `skip-already`, `skip-small`, `skip-larger`, `skip-no-backup`, `skip-animated`, `skip-unreadable`, `error*`.

변환 뒤에는 CloudFront(asset.dudoong.com) 무효화를 걸어야 새 본문이 나간다.

## 되돌리기

```bash
aws s3 cp s3://dudoong-image-originals/<키> s3://dudoong/<키> --acl public-read   # 메타데이터 포함 원본 복원
```

90일이 지나 DEEP_ARCHIVE 로 넘어간 뒤에는 `restore-object` 로 먼저 꺼내야 한다(최대 48시간). 복원 뒤 CloudFront 무효화.
