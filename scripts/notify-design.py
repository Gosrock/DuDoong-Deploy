#!/usr/bin/env python3
"""스테이징에 새로 반영된 디자인 이슈(Design Sync)를 디스코드에 알린다.

사용: notify-design.py <상태 파일> [--new <커밋>] [--dry-run]
- 상태 파일: 지난번에 알린 프론트 커밋. 없으면 이번 커밋만 적고 보내지 않는다(옛 이슈가 한꺼번에 나가지 않게).
- 지금 떠 있는 프론트 커밋은 스테이징 첫 화면의 ?dpl=<커밋> 에서 읽는다.
- DISCORD_BOT_TOKEN·DISCORD_DESIGN_CHANNEL_ID 중 하나라도 없거나 --dry-run 이면 내용만 출력하고 상태를 바꾸지 않는다.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import urllib.request

OWNER, NAME = "Gosrock", "dudoong-frontend-v2"
STAGING = "https://staging.dudoong.com"
LABEL = "Design Sync"
LIMIT = 1900  # 디스코드 글자 수 상한은 2000
UA = "DiscordBot (https://github.com/Gosrock/DuDoong-Deploy, 1.0)"
DISCORD = os.environ.get("DISCORD_API", "https://discord.com/api/v10")  # 시험 때만 바꾼다


class GhError(Exception):
    pass


def gh(*args):
    done = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if done.returncode:
        raise GhError(done.stderr.strip())
    return json.loads(done.stdout)


def live_commit():
    req = urllib.request.Request(STAGING + "/", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as res:
        found = re.search(r"dpl=([0-9a-f]{40})", res.read().decode("utf-8", "replace"))
    if not found:
        raise SystemExit("스테이징 첫 화면에서 프론트 커밋을 찾지 못했다")
    return found.group(1)


def merged_prs(old, new):
    """old 다음부터 new 까지의 PR 번호(스쿼시 머지 제목 끝의 (#번호)). 옛 버전으로 되돌린 배포면 None."""
    pages = gh("--paginate", "--slurp", f"repos/{OWNER}/{NAME}/compare/{old}...{new}?per_page=100")
    if pages[0]["status"] == "behind":
        return None
    titles = [c["commit"]["message"].splitlines()[0] for page in pages for c in page["commits"]]
    return [int(m.group(1)) for t in titles if (m := re.search(r"\(#(\d+)\)$", t))]


def design_issues(prs):
    query = """query($o:String!,$n:String!,$p:Int!){repository(owner:$o,name:$n){pullRequest(number:$p){
      closingIssuesReferences(first:50){nodes{number title body url state labels(first:20){nodes{name}}}}}}}"""
    found = {}
    for pr in prs:
        data = gh("graphql", "-f", f"query={query}", "-f", f"o={OWNER}", "-f", f"n={NAME}", "-F", f"p={pr}")
        pull = data["data"]["repository"]["pullRequest"]
        for issue in pull["closingIssuesReferences"]["nodes"] if pull else []:
            if issue["state"] == "CLOSED" and LABEL in [x["name"] for x in issue["labels"]["nodes"]]:
                found[issue["number"]] = issue
    return [found[n] for n in sorted(found)]


def line(issue):
    title = re.sub(r"^\[[^\]]*\]\s*", "", issue["title"])
    screen, _, change = title.partition(" — ")
    clean = lambda s: re.sub(r"([\\*_~`|\[\]<>])", r"\\\1", s.strip())
    text = f"· **{clean(screen)}**" + (f": {clean(change)}" if change else "")
    figma = re.search(r"\((https://www\.figma\.com/[^)\s>]+)\)", issue["body"] or "")
    name, url = ("피그마", figma.group(1)) if figma else ("이슈", issue["url"])
    return f"{text} ([{name}](<{url}>))"


def message(issues):
    head = f"🎨 스테이징에 디자인 {len(issues)}건이 반영됐어요\n<{STAGING}>\n"
    tail = "\n괜찮으면 ✅, 다르면 이 글에 답글로 남겨 주세요"
    lines = []
    for index, issue in enumerate(issues):
        rest = f"\n· 그 밖에 {len(issues) - index}건"
        if len(head + "\n".join([*lines, line(issue)]) + rest + tail) > LIMIT:
            lines.append(rest.strip())
            break
        lines.append(line(issue))
    return head + "\n".join(lines) + tail


def send(token, channel, content):
    # 이슈 제목에 @everyone 이 있어도 아무도 부르지 않게 한다
    body = json.dumps({"content": content, "allowed_mentions": {"parse": []}}).encode()
    headers = {"Authorization": f"Bot {token}", "Content-Type": "application/json", "User-Agent": UA}
    req = urllib.request.Request(f"{DISCORD}/channels/{channel}/messages", body, headers)
    urllib.request.urlopen(req, timeout=20).close()


def main():
    args = argparse.ArgumentParser()
    args.add_argument("state", type=pathlib.Path)
    args.add_argument("--new")
    args.add_argument("--dry-run", action="store_true")
    args = args.parse_args()
    token = os.environ.get("DISCORD_BOT_TOKEN", "")
    channel = os.environ.get("DISCORD_DESIGN_CHANNEL_ID", "")
    preview = args.dry_run or not (token and channel)

    new = args.new or live_commit()
    old = args.state.read_text().strip() if args.state.exists() else ""
    print(f"프론트 커밋: {old[:7] or '기록 없음'} → {new[:7]}")
    prs = []
    if not old:
        print("::warning::지난 알림 기록이 없다(첫 실행 또는 캐시 만료). 이번 커밋부터 다시 센다")
    elif old != new:
        try:
            prs = merged_prs(old, new)
        except GhError as error:
            if "HTTP 404" not in str(error):
                raise
            print(f"::warning::지난 커밋 {old[:7]} 을 찾을 수 없다. 이번 커밋부터 다시 센다")
    if prs is None:
        print("옛 버전으로 되돌린 배포 — 알리지 않고 기록도 그대로 둔다")
        return
    issues = design_issues(prs)
    if issues:
        content = message(issues)
        print(content)
        if not preview:
            send(token, channel, content)
    else:
        print("새로 알릴 디자인 이슈 없음")
    if preview:
        print("(미리보기 — 보내지 않음)")
        return
    args.state.parent.mkdir(parents=True, exist_ok=True)
    args.state.write_text(new + "\n")


if __name__ == "__main__":
    main()
