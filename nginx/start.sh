#!/bin/bash
# nginx 오류 로그는 형식을 바꿀 수 없어 요청 줄·업스트림·Referer 가 쿼리까지 남는다 (Backend #1069).
# 표준 오류를 sed 로 걸러 `?` 뒤(검색어·전화번호·토큰)와 선물·초대 링크 토큰을 가린 뒤 내보낸다.
# exec 라서 nginx 가 PID 1 이고, docker stop·reload 신호를 그대로 받는다.
exec nginx -g 'daemon off;' 2> >(exec sed -u -E \
    -e 's/\?[^ ]*/?***/g' \
    -e 's#/(gifts|host-invitations)/[^/ ,"?]+#/\1/***#g' >&2)
