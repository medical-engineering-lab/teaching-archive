#!/usr/bin/env bash
set -u
API=http://127.0.0.1:8000/api/v1
T() {
  local u="$1" p="$2"
  local tk
  tk=$(curl -s -X POST "$API/auth/login" -H 'Content-Type: application/json' -H 'Origin: http://127.0.0.1:8088' \
    -d "{\"username\":\"$u\",\"password\":\"$p\"}" \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])' 2>/dev/null)
  [ -z "$tk" ] && { echo "$u 登录失败"; return; }
  local all dept1
  all=$(curl -s "$API/archives?page_size=1" -H "Authorization: Bearer $tk" | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["total"])' 2>/dev/null)
  dept1=$(curl -s "$API/archives?page_size=1&department_id=1" -H "Authorization: Bearer $tk" | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"].get("total"))' 2>/dev/null)
  printf '%-14s 全部=%-5s 院系级=%s\n' "$u" "$all" "$dept1"
}
T "GM" "1234567890"
T "院系管理员" "1234567890"
T "030546" "1234567890"
T "030740" "1234567890"
T "004008" "1234567890"
