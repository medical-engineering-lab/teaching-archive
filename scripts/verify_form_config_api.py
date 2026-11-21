"""实测「表格配置」接口：新增 / 编辑 / 停用 / 启用 + 权限边界（走真实 HTTP）。

2026-11-18 需求：原「表格库」只读，改成「表格配置」后需验证：
1. 学院管理员（`form:manage`）能增删改；
2. 超级管理员能增删改（代码层给 `ALL_PERMISSION_CODES`，不需 DB 绑定）；
3. 教研室管理员**不能**（只有 `form:view`）→ 期望 403；
4. 重号被拒（409）、表号格式非法被拒（400）。

用法（后端已在 127.0.0.1:8000）：
    /opt/tams/venv/bin/python scripts/verify_form_config_api.py
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"
CSRF_BY_TOKEN: dict[str, str] = {}

COLLEGE = "院系管理员"
SUPER = "GM"
DEPARTMENT = "教研管理员"

# 表号唯一性检查**不按 status 过滤**（软删的表号保持占用，防止历史档案同号两表）。
# 固定测试号跑几次就撞，用时间戳后缀保证每次唯一。
_SEQ = int(time.time()) % 50000
TEST_NO = f"S98-{_SEQ}"
TEST_NO_EDITED = f"S98-{_SEQ + 1}"
SUPER_NO = f"S97-{_SEQ}"


def login(username: str) -> str:
    request = urllib.request.Request(
        BASE + "/auth/login",
        data=json.dumps({"username": username, "password": PWD}).encode(),
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=60) as resp:
        payload = json.loads(resp.read().decode())
        cookies = resp.headers.get_all("Set-Cookie") or []
    token = payload["data"]["access_token"]
    for head in cookies:
        if head.startswith("tams_csrf="):
            CSRF_BY_TOKEN[token] = head.split("=", 1)[1].split(";", 1)[0]
            break
    if not CSRF_BY_TOKEN.get(token):
        raise SystemExit(f"登录 {username} 未拿到 tams_csrf Cookie")
    return token


def req(method: str, path: str, token: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", f"Bearer {token}")
    if method.upper() not in ("GET", "HEAD", "OPTIONS"):
        csrf = CSRF_BY_TOKEN[token]
        request.add_header("X-CSRF-Token", csrf)
        request.add_header("Cookie", f"tams_csrf={csrf}")
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}


OPERATIONS: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    OPERATIONS.append((ok, label))
    print(("  ✅ " if ok else "  ❌ ") + label)


def cleanup(token: str) -> None:
    """把测试表停用掉（软删），避免污染演示数据。"""
    for status_filter in (1, 0):
        status, payload = req(f"GET", f"/archive-forms?status={status_filter}", token)
        if status != 200:
            continue
        for row in payload.get("data") or []:
            if (row.get("display_no") or "") in (TEST_NO, TEST_NO_EDITED, SUPER_NO):
                if row.get("status") == 1:
                    req("DELETE", f"/archive-forms/{row['id']}", token)


def main() -> None:
    college = login(COLLEGE)
    cleanup(college)

    print(f"\n① 学院管理员（{COLLEGE}）")
    status, payload = req(
        "POST",
        "/archive-forms",
        college,
        {"display_no": TEST_NO, "name": "表格配置自测表", "form_type": "repeating"},
    )
    check(status == 200, f"新增表格 HTTP {status}")
    form_id = (payload.get("data") or {}).get("id")
    if not form_id:
        raise SystemExit(f"新增失败，无法继续：{payload}")
    print(f"     id={form_id} display_no={(payload['data']).get('display_no')}")

    status, payload = req(
        "POST",
        "/archive-forms",
        college,
        {"display_no": TEST_NO, "name": "重号表", "form_type": "repeating"},
    )
    check(status == 409, f"重号被拒 HTTP {status}（期望 409）")

    status, payload = req(
        "POST",
        "/archive-forms",
        college,
        {"display_no": "乱写的", "name": "格式错", "form_type": "repeating"},
    )
    check(status == 400, f"表号格式非法被拒 HTTP {status}（期望 400）")

    status, payload = req(
        "PUT",
        f"/archive-forms/{form_id}",
        college,
        {"name": "表格配置自测表（改名）", "form_type": "doc"},
    )
    data = payload.get("data") or {}
    check(
        status == 200 and data.get("name") == "表格配置自测表（改名）" and data.get("form_type") == "doc",
        f"改表名与类型 HTTP {status} → {data.get('name')} / {data.get('form_type')}",
    )

    status, payload = req(
        "PUT", f"/archive-forms/{form_id}", college, {"display_no": TEST_NO_EDITED}
    )
    data = payload.get("data") or {}
    check(
        status == 200 and data.get("display_no") == TEST_NO_EDITED,
        f"改表号 HTTP {status} → {data.get('display_no')}",
    )

    status, payload = req("DELETE", f"/archive-forms/{form_id}", college)
    data = payload.get("data") or {}
    check(status == 200 and data.get("status") == 0, f"停用（软删）HTTP {status} → status={data.get('status')}")

    status, payload = req("GET", "/archive-forms?status=1", college)
    visible = [r for r in (payload.get("data") or []) if r.get("display_no") == TEST_NO_EDITED]
    check(status == 200 and not visible, "停用后不出现在启用列表里")

    status, payload = req("GET", "/archive-forms?status=0", college)
    archived = [r for r in (payload.get("data") or []) if r.get("display_no") == TEST_NO_EDITED]
    check(status == 200 and len(archived) == 1, "「含已停用」能查到这条")

    status, payload = req("PUT", f"/archive-forms/{form_id}", college, {"status": 1})
    data = payload.get("data") or {}
    check(status == 200 and data.get("status") == 1, f"重新启用 HTTP {status} → status={data.get('status')}")

    print(f"\n② 教研室管理员（{DEPARTMENT}）—— 期望无权限")
    department = login(DEPARTMENT)
    status, payload = req(
        "POST",
        "/archive-forms",
        department,
        {"display_no": "S97-1", "name": "教研室越权表", "form_type": "repeating"},
    )
    check(status in (403, 401), f"新增被拒 HTTP {status}（期望 403）")
    status, payload = req("DELETE", f"/archive-forms/{form_id}", department)
    check(status in (403, 401), f"停用被拒 HTTP {status}（期望 403）")
    status, payload = req("GET", "/archive-forms?status=1", department)
    check(status == 200, f"仍然可以只读查看 HTTP {status}")

    print(f"\n③ 超级管理员（{SUPER}）")
    super_token = login(SUPER)
    status, payload = req(
        "POST",
        "/archive-forms",
        super_token,
        {"display_no": SUPER_NO, "name": "超管自测表", "form_type": "repeating"},
    )
    check(status == 200, f"超管新增 HTTP {status}")
    super_id = (payload.get("data") or {}).get("id")
    if super_id:
        status, _ = req("DELETE", f"/archive-forms/{super_id}", super_token)
        check(status == 200, f"超管停用 HTTP {status}")

    cleanup(college)

    failed = [label for ok, label in OPERATIONS if not ok]
    print(f"\n合计 {len(OPERATIONS)} 项，失败 {len(failed)} 项")
    if failed:
        for label in failed:
            print("  ✗", label)
        raise SystemExit(1)


main()
