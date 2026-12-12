# 5단계 설정안: asset.dudoong.com CloudFront 캐시 (Deploy #145)

**2026-12-12 적용 완료.** (4단계 확인 뒤 적용했다. `immutable` 로 1년 캐시된 응답은 브라우저에서 되돌릴 수 없다.)

- 정책 이름: 캐시 `dudoong-asset-images-1y`·`dudoong-asset-common-short`, 응답 헤더 `dudoong-asset-images-immutable`·`dudoong-asset-common-short`
- 확인: `production/` 이미지 `cache-control: public, max-age=31536000, immutable`, Origin 있으면 `access-control-allow-origin: *`(캐시 Hit 에서도), `common/` `max-age=3600`, `/favicon.ico` 204 그대로, 프리플라이트 200
- AWS CLI 2.2.x 에는 `create-response-headers-policy` 가 없다 → boto3 로 만들었다

## 적용 전 설정 (2026-12-12)

- 기본 동작: 옛 방식 `ForwardedValues`, TTL 최소 0 / 기본 86400 / 최대 31536000
- 캐시 키에 `Origin`, `Access-Control-Request-Method`, `Access-Control-Request-Headers` 헤더가 들어 있다. 같은 이미지가 출처별로 따로 캐시된다
- 응답 헤더 정책 없음. S3 객체에 Cache-Control 없음
- `/favicon.ico` 동작은 관리형 CachingOptimized 정책 (그대로 둔다)
- S3 버킷 CORS: 모든 출처 `*`, GET·HEAD·PUT
- 백업: 공개 리포에 두지 않는다. 로컬 `~/Desktop/dudoong-cf-backup/asset-dudoong-com-20261212.json` (`get-distribution-config` 원문, ETag 포함)

## 바꿀 내용

| 동작 | 캐시 정책 | 원본 요청 정책 | 응답 헤더 정책 |
|---|---|---|---|
| 기본(`*`) | `cache-policy-images-1y.json` (TTL 1년, 헤더·쿠키·쿼리 제외, gzip·br) | 관리형 `CORS-S3Origin` (`88a5eaf4-2fd4-4709-b370-b4c650ea3fcf`) | `response-headers-images-immutable.json` |
| `/common/*` (새로, 맨 앞) | `cache-policy-common-short.json` (기본 1시간, 최대 1일) | 관리형 `CORS-S3Origin` | `response-headers-common-short.json` |
| `/favicon.ico` | 그대로 | 그대로 | 그대로 |

- 응답 헤더 정책에 **CORS(`*`, OriginOverride)를 넣는 이유**: `CORS-S3Origin` 만 쓰면 Origin 이 원본으로는 가지만 캐시 키에는 없다. Origin 없이 들어온 요청의 응답(ACAO 없음)이 캐시돼, 나중의 CORS 요청에도 ACAO 없이 나갈 수 있다. 응답 헤더 정책이 항상 `Access-Control-Allow-Origin: *` 를 붙이면 지금 S3 CORS(`*`)와 같은 결과가 된다.
- `common/` 은 배너·아이콘처럼 같은 키로 덮어쓰는 파일이라 immutable 을 걸지 않는다.
- `production/`·`staging/` 키는 업로드마다 UUID 라서 1년 immutable 이 안전하다. 단, 앞으로 같은 키에 덮어쓰기(재변환, 원본 복구)를 하면 이미 받아 간 브라우저에는 반영되지 않는다.

## 적용 순서

```bash
export AWS_PROFILE=dudoong-infra-admin
aws cloudfront create-cache-policy --cache-policy-config file://cache-policy-images-1y.json
aws cloudfront create-cache-policy --cache-policy-config file://cache-policy-common-short.json
aws cloudfront create-response-headers-policy --response-headers-policy-config file://response-headers-images-immutable.json
aws cloudfront create-response-headers-policy --response-headers-policy-config file://response-headers-common-short.json
# 받은 정책 ID 4개로 DistributionConfig 를 고친다:
#  - DefaultCacheBehavior 에서 ForwardedValues·MinTTL·DefaultTTL·MaxTTL 을 지우고
#    CachePolicyId / OriginRequestPolicyId / ResponseHeadersPolicyId 를 넣는다
#  - CacheBehaviors 맨 앞에 PathPattern "/common/*" 동작을 넣는다 (Quantity 도 +1)
aws cloudfront update-distribution --id <배포ID> --if-match <ETag> --distribution-config file://new-config.json
```

확인: `curl -sI https://asset.dudoong.com/<production 키>` 에 `cache-control: public, max-age=31536000, immutable`, `access-control-allow-origin: *` 가 붙는지, `common/` 은 `max-age=3600` 인지 본다.

## 되돌리기

백업 JSON 의 `DistributionConfig` 로 `update-distribution` 한다 (ETag 는 그때 다시 받은 값). 이미 1년으로 받아 간 브라우저 캐시는 되돌릴 수 없다.
