#!/usr/bin/env python3
"""이미지 버킷 알림에 자동 축소 Lambda 를 붙이거나 뗀다 (Deploy #145).

버킷 알림 설정은 PUT 하면 통째로 바뀐다. 그래서 지금 설정을 읽고, Id 가 `dd-image-optimize-` 로 시작하는
우리 항목만 더하거나 빼서 다시 넣는다. 다른 알림(SNS·SQS·다른 Lambda·EventBridge)은 그대로 둔다.

  python3 bucket_notify.py show
  python3 bucket_notify.py add --function-arn <ARN> --prefix production/ --prefix staging/
  python3 bucket_notify.py remove --prefix tmp-optimize-test/     # 그 접두어 항목만 뗀다
  python3 bucket_notify.py remove                                  # 우리 항목 전부 뗀다
"""
import argparse
import json

import boto3

ID_PREFIX = "dd-image-optimize-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["show", "add", "remove"])
    ap.add_argument("--bucket", default="dudoong")
    ap.add_argument("--function-arn")
    ap.add_argument("--prefix", action="append", default=[])
    args = ap.parse_args()

    s3 = boto3.client("s3", region_name="ap-northeast-2")
    conf = s3.get_bucket_notification_configuration(Bucket=args.bucket)
    conf.pop("ResponseMetadata", None)
    if args.action == "show":
        print(json.dumps(conf, indent=2, ensure_ascii=False))
        return

    ids = {ID_PREFIX + p.strip("/").replace("/", "-") for p in args.prefix}
    lambdas = conf.get("LambdaFunctionConfigurations", [])
    if args.action == "remove":
        lambdas = [c for c in lambdas
                   if not c.get("Id", "").startswith(ID_PREFIX) or (ids and c["Id"] not in ids)]
    else:
        if not args.function_arn or not args.prefix:
            ap.error("add 에는 --function-arn 과 --prefix 가 필요하다")
        lambdas = [c for c in lambdas if c.get("Id") not in ids]
        for p in args.prefix:
            lambdas.append({
                "Id": ID_PREFIX + p.strip("/").replace("/", "-"),
                "LambdaFunctionArn": args.function_arn,
                "Events": ["s3:ObjectCreated:*"],
                "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": p}]}},
            })
    if lambdas:
        conf["LambdaFunctionConfigurations"] = lambdas
    else:
        conf.pop("LambdaFunctionConfigurations", None)
    s3.put_bucket_notification_configuration(Bucket=args.bucket, NotificationConfiguration=conf)
    print(json.dumps(s3.get_bucket_notification_configuration(Bucket=args.bucket).get(
        "LambdaFunctionConfigurations", []), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
