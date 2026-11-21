#!/usr/bin/env bash
# 临时验证：院系级档案筛选（department_id = 学院 id）在 API 上的实际返回量
set -u
API=http://127.0.0.1:8000/api/v1

TOKEN=$(curl -s -X POST "$API/auth/login" \
  -H 'Content-Type: application/json' \
  -H 'Origin: http://127.0.0.1:8088' \
  -d '{"username":"院系管理员","password":"1234567890"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])' 2>/dev/null)

if [ -z "${TOKEN:-}" ]; then
  echo "登录失败"
  exit 1
fi
echo "登录成功（院系管理员）"

T() {
  curl -s "$API/archives?page_size=1&$1" -H "Authorization: Bearer $TOKEN" \
    | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d.get("data",{}).get("total","ERR"))' 2>/dev/null
}

echo -n "全部（无 department_id）          total = "; T ""
echo -n "department_id=1（医学信息学系/院系） total = "; T "department_id=1"
echo -n "department_id=2（计算机应用教研室）  total = "; T "department_id=2"
echo -n "department_id=4（信息系统教研室）    total = "; T "department_id=4"
echo -n "department_id=7（学生部门）          total = "; T "department_id=7"
# 注：id=3 是历史遗留（已删除的旧教研室），这里故意不列；
# 组织 id 不连续是正常的（2/4/7），下拉选项值一律取接口返回的真实 id。
