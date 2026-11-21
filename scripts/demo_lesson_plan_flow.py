"""演示链路：教研室主任分配教案档案 → 教师填写教案 → 教师提交 → 主任审核通过。

    /opt/tams/venv/bin/python /mnt/h/档案/scripts/demo_lesson_plan_flow.py [--step N]
        [--teacher 用户名] [--teacher-id 用户ID] [--name 档案名]

分步执行，每步打印真实响应，便于观察在哪一环卡住：
    1  登录三个账号
    2  教研室主任建档并把负责人指派给该教师（=「分配教学档案」）
    3  教师确认可见并填写教案（保存草稿）
    4  教师提交档案 → submitted
    5  教研室主任审核通过 → archived
    6  归档后核验（状态 / 教案字段 / 归档件 / 时间轴 / 通知）

教师默认 `079052`（赵峻，id 173）；换人举例：
    --teacher 070748 --teacher-id 174
（2026-11-18：账号改为真实花名册工号制，教研室主任 = `030546` 刘跃娟）
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:8000/api/v1"
PWD = "1234567890"

COLLEGE_ID = 1          # 医学信息学系
DEPT_ID = 2             # 计算机应用教研室
CATEGORY_ID = 42        # 教学制度与记录 / 教案书写制度及教案
FORM_ID = 6             # 教案（演示表）T42
YEAR = 2026

# 由 `--teacher/--teacher-id` 覆盖（见 main）；给默认值便于 IDE / 旧调用方式
TEACHER_USERNAME = "079052"
TEACHER_ID = 173
TEACHER_NAME = "赵峻"

STATE_FILE = "/tmp/tams_lesson_flow.json"

# 双提交 CSRF：登录响应的 `Set-Cookie: tams_csrf=...`，写请求要原样放进 `X-CSRF-Token` 头
CSRF_BY_TOKEN: dict[str, str] = {}


def _capture_csrf(token: str, resp) -> None:
    for head in resp.headers.get_all("Set-Cookie") or []:
        if head.startswith("tams_csrf="):
            CSRF_BY_TOKEN[token] = head.split("=", 1)[1].split(";", 1)[0]


def _multipart(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = "----tams" + uuid.uuid4().hex
    lines: list[bytes] = []
    for key, value in fields.items():
        lines.append(f"--{boundary}".encode())
        lines.append(f'Content-Disposition: form-data; name="{key}"'.encode())
        lines.append(b"")
        lines.append(str(value).encode())
    lines.append(f"--{boundary}--".encode())
    lines.append(b"")
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def req(method: str, path: str, token: str | None = None, body=None, form=None):
    url = BASE + path
    if form is not None:
        data, ctype = _multipart(form)
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", ctype)
    else:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        if data:
            request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
        csrf = CSRF_BY_TOKEN.get(token)
        if csrf and method.upper() not in ("GET", "HEAD", "OPTIONS"):
            request.add_header("X-CSRF-Token", csrf)
            request.add_header("Cookie", f"tams_csrf={csrf}")
    try:
        with urllib.request.urlopen(request, timeout=90) as resp:
            if token:
                _capture_csrf(token, resp)
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:400]}


def login(username: str) -> str:
    """登录并顺手抓 `tams_csrf`（登录时还不知道 token，所以不能复用 req 的捕获逻辑）。"""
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
        raise SystemExit(f"登录 {username} 未拿到 tams_csrf Cookie，写请求会 40303")
    return token


def show(tag: str, status: int, payload) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    print(f"  [{tag}] HTTP {status}  {text[:420]}")
    if len(text) > 420:
        print(f"        …（共 {len(text)} 字符）")


def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


LESSON = {
    "course_name": "医学信息学导论",
    "teach_object": "2024 级医学信息工程 1 班（48 人）",
    "hours": "32",
    "objective": "掌握医院信息系统（HIS）的基本组成与数据流；能读懂门诊挂号、住院医嘱两条业务链路；"
    "理解电子病历的结构化录入对临床科研的价值。",
    "key_points": "重点：HIS 三大子系统（挂号收费 / 临床诊疗 / 药房物资）的职责边界与数据交换。\n"
    "难点：医嘱闭环（开立 → 审核 → 执行 → 计费）中各节点的状态流转。",
    "process": "1) 导入（10 分钟）：以一次门诊就诊为线索，提问「你交的 15 元挂号费去哪了」。\n"
    "2) 讲授（25 分钟）：HIS 总体架构与数据流图，逐段拆解门诊 / 住院两条链路。\n"
    "3) 演示（15 分钟）：演示环境走一遍医嘱开立与执行，观察状态变化。\n"
    "4) 讨论（10 分钟）：结构化病历与自由文本病历的取舍。\n"
    "5) 小结（5 分钟）：回到导入问题，画完整数据流。",
    "homework": "绘制本校附属医院门诊业务的数据流图（含挂号、就诊、检查、取药四个环节），下节课交。",
}


def step1() -> dict:
    print("\n[1] 登录")
    tokens = {
        "room": login("030546"),            # 刘跃娟，计算机应用教研室主任
        "teacher": login(TEACHER_USERNAME),   # 被分配的教师
        "super": login("GM"),
    }
    print(f"  三个账号登录成功（030546 刘跃娟 / {TEACHER_USERNAME} / GM）")
    return {"tokens": tokens}


def step2(state: dict) -> dict:
    print(f"\n[2] 教研室主任把教案档案分配给 {TEACHER_NAME}（id={TEACHER_ID}）")
    status, payload = req(
        "POST",
        "/archives",
        state["tokens"]["room"],
        form={
            "name": f"2026-2027-1 教案（{TEACHER_NAME}）-{YEAR}",
            "category_id": CATEGORY_ID,
            "college_id": COLLEGE_ID,
            "department_id": DEPT_ID,
            "year": YEAR,
            "responsible_user_id": TEACHER_ID,
            "archive_type": "PROJECT",
            "form_id": FORM_ID,
            "description": "教研室主任分配：请按课程填写教案，主任审核后归档。",
        },
    )
    show("建档", status, payload)
    data = payload.get("data") or {}
    return {
        "archive_id": data.get("archive_id"),
        "form_instance_id": data.get("form_instance_id"),
    }


def step3(state: dict) -> dict:
    print("\n[3] 教师视角：确认可见并填写教案")
    token = state["tokens"]["teacher"]
    aid = state["archive_id"]
    status, payload = req("GET", f"/archives/{aid}", token)
    detail = payload.get("data") or {}
    print(
        f"  [详情] HTTP {status} status={detail.get('status')} "
        f"responsible={detail.get('responsible_name')} uploader={detail.get('uploader_name')} "
        f"can_edit={detail.get('can_edit_metadata')}"
    )
    inst = state.get("form_instance_id")
    status, payload = req("GET", f"/archive-forms/instances/{inst}", token)
    show("读实例", status, payload)
    status, payload = req(
        "PUT",
        f"/archive-forms/instances/{inst}/draft",
        token,
        body={"content": LESSON},
    )
    show("保存教案草稿", status, payload)
    return {}


def step4(state: dict) -> dict:
    print("\n[4] 教师提交档案（进审核）")
    status, payload = req("POST", f"/archives/{state['archive_id']}/submit", state["tokens"]["teacher"])
    show("提交", status, payload)
    return {"after_submit": (payload.get("data") or {}).get("status")}


def step5(state: dict) -> dict:
    print("\n[5] 教研室主任审核通过")
    status, payload = req(
        "POST",
        f"/archives/{state['archive_id']}/review",
        state["tokens"]["room"],
        body={"action": "approve"},
    )
    show("审核", status, payload)
    return {"after_review": (payload.get("data") or {}).get("status")}


def step6(state: dict) -> None:
    print("\n[6] 归档后核验")
    teacher = state["tokens"]["teacher"]
    room = state["tokens"]["room"]
    aid = state["archive_id"]
    inst = state["form_instance_id"]

    status, payload = req("GET", f"/archives/{aid}", teacher)
    detail = payload.get("data") or {}
    print(
        f"  [教师看详情] status={detail.get('status')} "
        f"can_edit={detail.get('can_edit_metadata')} can_download={detail.get('can_download')}"
    )

    # 教案内容是否真的落库（7 个字段逐一回读）
    status, payload = req("GET", f"/archive-forms/instances/{inst}", teacher)
    data = payload.get("data") or {}
    content = (data.get("data") or {}).get("content") or data.get("content") or {}
    print(f"  [回读教案] editable={data.get('editable')} 字段数={len(content)}")
    for key in ("course_name", "teach_object", "hours", "objective", "process"):
        value = str(content.get(key, ""))
        print(f"      · {key}: {value[:46]}{'…' if len(value) > 46 else ''}")

    # 归档件（Phase 129 虚拟视图：按当前内容即时渲染，不落 archive_form_pdf）
    status, payload = req("GET", f"/archive-forms/instances/{inst}/pdf", room)
    items = payload.get("data") or []
    print(f"  [归档件] {len(items)} 条：{[(i.get('pdf_no'), i.get('virtual')) for i in items]}")

    status, payload = req("GET", f"/archives/{aid}/timeline", room)
    nodes = payload.get("data") or []
    nodes = nodes if isinstance(nodes, list) else nodes.get("items", [])
    print(f"  [时间轴] {len(nodes)} 条：")
    for node in nodes:
        print(
            f"      · {str(node.get('created_at', ''))[:19]} "
            f"{node.get('operation_type', '')} — {node.get('operator_name', '')}"
            f"（{node.get('result', '')}）"
        )

    status, payload = req("GET", "/notifications?page=1&page_size=5", teacher)
    notes = payload.get("data") or {}
    notes = notes.get("items", notes if isinstance(notes, list) else [])
    print(f"  [教师通知] {len(notes)} 条")
    for note in notes[:3]:
        print(f"      · {note.get('title') or note.get('type')} — {str(note.get('created_at'))[:19]}")


def main() -> int:
    global TEACHER_USERNAME, TEACHER_ID, TEACHER_NAME, STATE_FILE

    parser = argparse.ArgumentParser(description="教案分配 → 填写 → 提交 → 审核 全链路演示")
    parser.add_argument("--step", type=int, default=0, help="只跑某一步（1..6），默认全跑")
    parser.add_argument("--teacher", default=TEACHER_USERNAME, help="教师登录名，默认 079052（赵峻）")
    parser.add_argument("--teacher-id", type=int, default=TEACHER_ID, help="教师用户 id，默认 173")
    parser.add_argument("--name", default="", help="档案名里的教师显示名，默认沿用登录名")
    args = parser.parse_args()

    TEACHER_USERNAME = args.teacher
    TEACHER_ID = args.teacher_id
    TEACHER_NAME = args.name or args.teacher
    # 状态文件按教师分开：换个人跑不会覆盖上一条链路的 archive_id
    STATE_FILE = f"/tmp/tams_lesson_flow_{TEACHER_ID}.json"

    which = args.step
    state = load_state()
    # 每次运行都重新登录：CSRF 令牌只活在本次进程里，缓存旧 token 会让写请求 40303
    state.update(step1())
    save_state(state)
    if which in (0, 2) or "archive_id" not in state:
        state.update(step2(state))
        save_state(state)
    if which in (0, 3):
        step3(state)
        save_state(state)
    if which in (0, 4):
        state.update(step4(state))
        save_state(state)
    if which in (0, 5):
        state.update(step5(state))
        save_state(state)
    if which in (0, 6):
        step6(state)
    print(f"\nstate: {json.dumps({k: v for k, v in state.items() if k != 'tokens'}, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
