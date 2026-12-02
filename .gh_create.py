"""临时脚本：用本机 Git 凭据在 GitHub 创建公开仓库（不打印 token）。"""
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = "hap-installer"


def credential():
    p = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        timeout=90,
    )
    if p.returncode != 0:
        raise RuntimeError("git credential fill 失败: %s" % p.stderr.strip())
    data = {}
    for line in p.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k] = v
    return data.get("username"), data.get("password")


def api(path, method="GET", payload=None):
    url = "https://api.github.com" + path
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "Authorization": "Bearer %s" % TOKEN,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hap-installer-setup",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


USER, TOKEN = credential()
if not TOKEN:
    print("FAIL: 未找到 GitHub token")
    sys.exit(1)
print("凭据用户: %s (token 长度 %d)" % (USER, len(TOKEN)))

try:
    me = api("/user")
    print("GitHub 账号: %s" % me.get("login"))

    existing = api("/user/repos?per_page=100&affiliation=owner&sort=updated")
    hit = next((r for r in existing if r["name"].lower() == REPO), None)
    if hit:
        print("仓库已存在: %s" % hit["html_url"])
        print("CLONE_URL=%s" % hit["clone_url"])
        sys.exit(0)

    repo = api(
        "/user/repos",
        "POST",
        {
            "name": REPO,
            "private": False,
            "description": "OpenHarmony HAP 一键安装器：内置 hdc 与 RK35 驱动，免装 DevEco",
            "auto_init": False,
        },
    )
    print("创建成功: %s" % repo["html_url"])
    print("CLONE_URL=%s" % repo["clone_url"])
except urllib.error.HTTPError as e:
    msg = e.read().decode("utf-8", "replace")
    print("HTTP %s: %s" % (e.code, msg[:500]))
    sys.exit(1)
